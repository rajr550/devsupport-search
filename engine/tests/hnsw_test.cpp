#include "devsupport/engine/hnsw.hpp"

#include <gtest/gtest.h>

#include <array>
#include <random>
#include <stdexcept>
#include <thread>

namespace devsupport::engine {
namespace {

using Point = std::array<float, 2>;

TEST(HnswTest, ValidatesOptionsAndQuery) {
  EXPECT_THROW(HnswIndex(2, Metric::kL2, 1), std::invalid_argument);
  EXPECT_THROW(HnswIndex(2, Metric::kL2, 8, 7), std::invalid_argument);
  HnswIndex index(2, Metric::kL2);
  EXPECT_TRUE(index.Search(Point{}, 3).empty());
  EXPECT_THROW(index.Insert(1, {}), std::invalid_argument);
  EXPECT_THROW(index.Search({}, 1), std::invalid_argument);
  EXPECT_THROW(index.Search(Point{}, 0), std::invalid_argument);
  EXPECT_THROW(index.Search(Point{}, 1, 0), std::invalid_argument);
}

TEST(HnswTest, TiesRetriesAndTombstones) {
  HnswIndex index(2, Metric::kInnerProduct, 4, 16);
  const Point p{4, 3};
  EXPECT_TRUE(index.Insert(100, p));
  EXPECT_FALSE(index.Insert(100, p));
  EXPECT_THROW(index.Insert(100, Point{1, 0}), std::invalid_argument);
  index.Insert(3, p);
  index.Insert(4, Point{-4, -3});
  EXPECT_EQ(index.Search(p, 1), index.SearchExact(p, 1));
  EXPECT_TRUE(index.Delete(100));
  EXPECT_FALSE(index.Delete(100));
  EXPECT_THROW(index.Insert(100, p), std::invalid_argument);
  EXPECT_EQ(index.Search(p, 5), index.SearchExact(p, 5));
  index.Delete(3);
  index.Delete(4);
  EXPECT_TRUE(index.Search(p, 3).empty());
  index.Insert(5, p);
  EXPECT_EQ(index.Search(p, 2), index.SearchExact(p, 2));
}

TEST(HnswTest, IdenticalEmbeddingsStillReturnAllRequestedLabels) {
  HnswIndex index(2, Metric::kL2, 2, 4);
  for (uint64_t label = 1; label <= 50; ++label) {
    index.Insert(label, Point{});
  }
  EXPECT_EQ(index.Search(Point{}, 60), index.SearchExact(Point{}, 60));
}

TEST(HnswTest, MatchesExactOnSmallRandomSets) {
  for (const auto metric : {Metric::kL2, Metric::kInnerProduct}) {
    std::mt19937 rng(41);
    auto sample = [&]() {
      std::array<float, 8> point;
      for (auto& x : point) {
        x = static_cast<float>(rng() % 1000) - 500;
      }
      return point;
    };
    HnswIndex index(8, metric, 8, 64);
    for (uint64_t i = 0; i < 128; ++i) {
      index.Insert(i, sample());
    }
    for (uint64_t i = 0; i < 128; i += 3) {
      index.Delete(i);
    }
    for (int i = 0; i < 30; ++i) {
      const auto query = sample();
      EXPECT_EQ(index.Search(query, 10, 128), index.SearchExact(query, 10));
    }
  }
}

TEST(HnswTest, RoutesThroughDeletedNodesWithNarrowBeam) {
  HnswIndex index(2, Metric::kL2, 4, 32);
  for (int i = 0; i < 100; ++i) {
    index.Insert(i, Point{static_cast<float>(i), 0});
  }
  for (int i = 1; i < 99; ++i) {
    index.Delete(i);
  }
  EXPECT_EQ(index.Search(Point{45, 0}, 2, 1), index.SearchExact(Point{45, 0}, 2));
}

TEST(HnswTest, ReadersCanSearchDuringInsertion) {
  HnswIndex index(2, Metric::kL2);
  index.Insert(0, Point{});
  auto read = [&]() {
    for (int i = 0; i < 100; ++i) {
      const auto hits = index.Search(Point{}, 1);
      ASSERT_EQ(hits.size(), 1U);
      EXPECT_EQ(hits.front().label, 0U);
    }
  };
  std::jthread a(read);
  std::jthread b(read);
  for (int i = 1; i < 60; ++i) {
    index.Insert(i, Point{static_cast<float>(i), 0});
  }
  EXPECT_EQ(index.Size(), 60U);
}

}  // namespace
}  // namespace devsupport::engine
