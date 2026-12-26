#include "devsupport/engine/durable.hpp"

#include <gtest/gtest.h>
#include <sys/wait.h>
#include <unistd.h>

#include <fstream>
#include <random>

namespace devsupport::engine {
namespace {
class DurableTest : public testing::Test {
 protected:
  std::filesystem::path dir;
  void SetUp() override {
    char path[] = "/tmp/devsupport-XXXXXX";
    ASSERT_NE(mkdtemp(path), nullptr);
    dir = path;
  }
  void TearDown() override { std::filesystem::remove_all(dir); }
};
TEST_F(DurableTest, SegmentRecoveryAndCompaction) {
  std::vector<Item> batch = {{1, {1, 2}}, {2, {2, 3}}, {3, {3, 4}}};
  {
    DurableIndex db(dir, 2, Metric::kInnerProduct, 32);
    for (auto& item : batch) db.Insert(std::span(&item, 1));
    EXPECT_TRUE(std::filesystem::exists(dir / "sealed-3.wal"));
    db.Delete(std::array<uint64_t, 1>{2});
  }
  {
    DurableIndex db(dir, 2, Metric::kInnerProduct, 32);
    EXPECT_EQ(db.GetStats().deleted, 1U);
    EXPECT_EQ(db.Compact(), 4U);
    EXPECT_EQ(db.GetStats().nodes, 2U);
    EXPECT_FALSE(std::filesystem::exists(dir / "sealed-3.wal"));
    db.Snapshot();
  }
  {
    DurableIndex db(dir, 2, Metric::kInnerProduct);
    EXPECT_EQ(db.GetStats().seq, 4U);
    EXPECT_EQ(db.GetStats().deleted, 0U);
    EXPECT_THROW(db.Insert(batch), std::invalid_argument);
    EXPECT_EQ(db.Insert(std::span(batch.data(), 1)), 4U);
    EXPECT_EQ(db.Search(batch[0].values, 3, 8).first.size(), 2U);
    db.Insert(std::vector<Item>{{4, {1, 3}}});
    db.Snapshot();
  }
  DurableIndex db(dir, 2, Metric::kInnerProduct);
  EXPECT_THROW(db.Insert(batch), std::invalid_argument);
}
TEST_F(DurableTest, RejectTruncatedSealedSegment) {
  {
    DurableIndex db(dir, 2, Metric::kL2, 1);
    db.Insert(std::vector<Item>{{1, {1, 0}}});
  }
  std::filesystem::resize_file(dir / "sealed-1.wal", 32);
  EXPECT_THROW(DurableIndex(dir, 2, Metric::kL2), std::runtime_error);
}
TEST_F(DurableTest, RoundTrip) {
  std::vector<Item> batch;
  for (uint64_t i = 1; i <= 150; i++) batch.push_back({i, {float(i), 1}});
  std::vector<Hit> expected;
  {
    DurableIndex db(dir, 2, Metric::kInnerProduct);
    EXPECT_THROW(DurableIndex(dir, 2, Metric::kInnerProduct), std::runtime_error);
    EXPECT_EQ(db.Insert(batch), 150U);
    EXPECT_EQ(db.Insert(batch), 150U);
    EXPECT_EQ(db.Delete(std::array<uint64_t, 2>{1, 2}), 152U);
    db.Snapshot();
    EXPECT_EQ(db.Delete(std::array<uint64_t, 1>{3}), 153U);
    expected = db.Search(batch.back().values, 10, 32).first;
  }
  std::ofstream(dir / "active.wal", std::ios::binary | std::ios::app) << "torn";
  {
    DurableIndex recovered(dir, 2, Metric::kInnerProduct);
    EXPECT_EQ(recovered.GetStats().deleted, 3U);
    EXPECT_EQ(recovered.GetStats().seq, 153U);
    EXPECT_EQ(recovered.Search(batch.back().values, 10, 32).first, expected);
    EXPECT_EQ(std::filesystem::file_size(dir / "active.wal"), 25U);
    recovered.Snapshot();
    recovered.Snapshot();
  }
  EXPECT_THROW(DurableIndex(dir, 2, Metric::kL2), std::runtime_error);
  std::ofstream(dir / "snap-153" / "vectors.bin", std::ios::binary | std::ios::app) << "bad";
  EXPECT_THROW(DurableIndex(dir, 2, Metric::kInnerProduct), std::runtime_error);
}
TEST_F(DurableTest, FailedBatchAndMidLogCorruption) {
  {
    DurableIndex db(dir, 2, Metric::kL2);
    EXPECT_THROW(db.Insert(std::vector<Item>{{1, {1, 2}}, {2, {3}}}), std::invalid_argument);
    EXPECT_EQ(db.GetStats().seq, 0U);
    db.Insert(std::vector<Item>{{1, {1, 2}}, {2, {3, 4}}});
  }
  std::fstream f(dir / "active.wal", std::ios::binary | std::ios::in | std::ios::out);
  f.seekp(8);
  f.put('x');
  f.close();
  EXPECT_THROW(DurableIndex(dir, 2, Metric::kL2), std::runtime_error);
}
TEST_F(DurableTest, EveryTailOffset) {
  for (int cut = 0; cut <= 37; ++cut) {
    auto path = dir / std::to_string(cut);
    {
      DurableIndex db(path, 2, Metric::kL2);
      std::vector<Item> items;
      for (uint64_t i = 1; i <= 1000; i++) items.push_back({i, {float(i), 0}});
      db.Insert(items);
    }
    std::filesystem::resize_file(path / "active.wal", 999 * 37 + cut);
    DurableIndex db(path, 2, Metric::kL2);
    EXPECT_EQ(db.GetStats().seq, cut == 37 ? 1000U : 999U);
  }
}
TEST_F(DurableTest, SnapshotIntegrity) {
  std::vector<std::vector<Hit>> expected;
  {
    DurableIndex db(dir, 2, Metric::kL2);
    std::vector<Item> items;
    for (uint64_t i = 0; i < 100; i++) items.push_back({i, {float(i), 0}});
    db.Insert(items);
    db.Snapshot();
    for (int i = 0; i < 1000; i++)
      expected.push_back(db.Search(std::array<float, 2>{i / 10.f, 0}, 10, 32).first);
  }
  {
    DurableIndex db(dir, 2, Metric::kL2);
    for (int i = 0; i < 1000; i++)
      EXPECT_EQ(db.Search(std::array<float, 2>{i / 10.f, 0}, 10, 32).first, expected[i]);
  }
  for (auto file : {"header.bin", "labels.bin", "vectors.bin", "level0.bin", "upper.bin"}) {
    auto path = dir / "snap-100" / file;
    std::filesystem::copy_file(path, dir / "copy",
                               std::filesystem::copy_options::overwrite_existing);
    std::fstream f(path, std::ios::binary | std::ios::in | std::ios::out);
    char x = f.get();
    f.seekp(0);
    f.put(x ^ 1);
    f.close();
    EXPECT_THROW(DurableIndex(dir, 2, Metric::kL2), std::runtime_error);
    std::filesystem::resize_file(path, 2);
    EXPECT_THROW(DurableIndex(dir, 2, Metric::kL2), std::runtime_error);
    std::filesystem::rename(dir / "copy", path);
  }
}
TEST_F(DurableTest, KillWriterDuringInsertAndSnapshot) {
  uint64_t acknowledged = 0;
  std::mt19937 rng(931);
  for (int run = 0; run < 50; run++) {
    int pipefd[2];
    ASSERT_EQ(pipe(pipefd), 0);
    pid_t pid = fork();
    ASSERT_GE(pid, 0);
    if (pid == 0) {
      close(pipefd[0]);
      DurableIndex db(dir, 2, Metric::kL2);
      uint64_t seq = db.GetStats().seq;
      for (int i = 0; i < 32; i++) {
        ++seq;
        db.Insert(std::vector<Item>{{seq, {float(seq), 0}}});
      }
      if (write(pipefd[1], &seq, sizeof(seq)) != sizeof(seq)) _exit(2);
      if (run % 2) db.Snapshot();
      for (;;) {
        ++seq;
        db.Insert(std::vector<Item>{{seq, {float(seq), 0}}});
      }
    }
    close(pipefd[1]);
    ASSERT_EQ(read(pipefd[0], &acknowledged, sizeof(acknowledged)), ssize_t(sizeof(acknowledged)));
    close(pipefd[0]);
    usleep(50 + rng() % 4000);
    ASSERT_EQ(kill(pid, SIGKILL), 0);
    int status = 0;
    ASSERT_EQ(waitpid(pid, &status, 0), pid);
    ASSERT_TRUE(WIFSIGNALED(status));
    ASSERT_EQ(WTERMSIG(status), SIGKILL);
    DurableIndex db(dir, 2, Metric::kL2);
    auto s = db.GetStats();
    ASSERT_GE(s.seq, acknowledged);
    auto hits = db.Search(std::array<float, 2>{0, 0}, s.seq, 64).first;
    ASSERT_EQ(hits.size(), s.seq);
    for (size_t j = 0; j < hits.size(); j++) ASSERT_EQ(hits[j].label, j + 1);
  }
}
}  // namespace
}  // namespace devsupport::engine
