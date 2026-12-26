#include "devsupport/engine/vector_store.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

#include "devsupport/engine/distance.hpp"

namespace devsupport::engine {
namespace {

using Vec = std::array<float, 2>;

TEST(DistanceTest, FractionalProductsAndSquaredDistance) {
  EXPECT_DOUBLE_EQ(DotProduct(Vec{0.5f, 0.5f}, Vec{1, 1}), 1);
  EXPECT_DOUBLE_EQ(SquaredL2(Vec{-1, 2}, Vec{3, -2}), 32);
  EXPECT_THROW(DotProduct(Vec{}, {}), std::invalid_argument);
  EXPECT_THROW(SquaredL2({}, Vec{}), std::invalid_argument);
  Vec v{3, 4};
  Normalize(v);
  EXPECT_FLOAT_EQ(v[0], 0.6f);
  EXPECT_FLOAT_EQ(v[1], 0.8f);
  const float large = std::numeric_limits<float>::max();
  EXPECT_TRUE(std::isfinite(SquaredL2(Vec{large, 0}, Vec{-large, 0})));
}

TEST(VectorStoreTest, NormalizesWithoutChangingTheInput) {
  VectorStore store(2, Metric::kInnerProduct);
  const Vec v{3, 4};
  EXPECT_TRUE(store.Insert(99, v));
  EXPECT_FALSE(store.Insert(99, v));
  EXPECT_FLOAT_EQ(store.Get(99)[0], 0.6f);
  EXPECT_EQ(v[0], 3);
  store.Insert(2, Vec{-10, 0});
  auto hits = store.Search(Vec{20, 0}, 10);
  ASSERT_EQ(hits.size(), 2U);
  EXPECT_EQ(hits[0].label, 99U);
  EXPECT_NEAR(hits[0].score, 0.6, 1e-6);
  EXPECT_EQ(hits[1].score, -1);
}

TEST(VectorStoreTest, ValidatesBeforeMutation) {
  EXPECT_THROW(VectorStore(0, Metric::kL2), std::invalid_argument);
  VectorStore store(2, Metric::kInnerProduct);
  EXPECT_THROW(store.Insert(1, {}), std::invalid_argument);
  EXPECT_THROW(store.Insert(1, Vec{}), std::invalid_argument);
  EXPECT_THROW(store.Insert(1, Vec{1, std::numeric_limits<float>::infinity()}),
               std::invalid_argument);
  EXPECT_THROW(store.Search(Vec{}, 1), std::invalid_argument);
  EXPECT_THROW(store.Search(Vec{1, 0}, 0), std::invalid_argument);
  EXPECT_THROW(store.Search({}, 1), std::invalid_argument);
  EXPECT_EQ(store.Size(), 0U);
  VectorStore l2(2, Metric::kL2);
  EXPECT_THROW(l2.Insert(5, Vec{0, std::numeric_limits<float>::quiet_NaN()}),
               std::invalid_argument);
  EXPECT_TRUE(l2.Search(Vec{}, 2).empty());
}

TEST(VectorStoreTest, StableLabelsTiesAndDeletes) {
  VectorStore store(2, Metric::kL2);
  constexpr uint64_t large = 1ULL << 42;
  store.Insert(large, Vec{0, 1});
  store.Insert(42, Vec{0, -1});
  store.Insert(9, Vec{1, 0});
  EXPECT_EQ(store.Search(Vec{}, 2), (std::vector<Hit>{{9, -1}, {42, -1}}));
  EXPECT_THROW(store.Insert(9, Vec{2, 0}), std::invalid_argument);
  EXPECT_TRUE(store.Delete(9));
  EXPECT_FALSE(store.Delete(9));
  EXPECT_FALSE(store.Delete(0));
  EXPECT_FALSE(store.Contains(9));
  EXPECT_TRUE(store.Contains(large));
  EXPECT_THROW(store.Get(9), std::out_of_range);
  EXPECT_THROW(store.Insert(9, Vec{1, 0}), std::invalid_argument);
  EXPECT_EQ(store.Size(), 2U);
  EXPECT_EQ(store.Search(Vec{}, 100), (std::vector<Hit>{{42, -1}, {large, -1}}));
}

TEST(VectorStoreTest, HeapMatchesIndependentFullSort) {
  std::mt19937 rng(123);
  VectorStore store(2, Metric::kL2);
  std::vector<Hit> expected;
  for (uint64_t i = 100; i > 0; --i) {
    const float x = static_cast<float>(rng() % 17);
    const float y = static_cast<float>(rng() % 17);
    store.Insert(i, Vec{x, y});
    expected.push_back({i, -((x - 3) * (x - 3) + (y - 5) * (y - 5))});
  }
  std::sort(expected.begin(), expected.end(), [](Hit a, Hit b) {
    return a.score == b.score ? a.label < b.label : a.score > b.score;
  });
  for (size_t k : {1, 2, 10, 100, 101}) {
    auto prefix = expected;
    prefix.resize(std::min(k, expected.size()));
    EXPECT_EQ(store.Search(Vec{3, 5}, k), prefix);
  }
}

}  // namespace
}  // namespace devsupport::engine
