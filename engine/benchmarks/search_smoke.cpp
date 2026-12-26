#include <algorithm>
#include <array>
#include <chrono>
#include <iostream>
#include <random>
#include <vector>

#include "devsupport/engine/hnsw.hpp"

namespace {
using namespace devsupport::engine;
using Clock = std::chrono::steady_clock;
using Vector = std::array<float, 32>;
constexpr int kRows = 1000;
constexpr int kQueries = 100;
constexpr int k = 10;

// Small synthetic workload for local checks. Only search is included in QPS.
void Run(Metric metric) {
  std::mt19937 rng(17);
  auto sample = [&]() {
    Vector point;
    for (auto& value : point) {
      value = static_cast<float>(rng() % 2001) - 1000;
    }
    return point;
  };
  HnswIndex index(32, metric, 8, 64);
  const auto start = Clock::now();
  for (int i = 0; i < kRows; ++i) {
    index.Insert(i, sample());
  }
  std::cout << (metric == Metric::kL2 ? "L2" : "cosine")
            << " build_seconds=" << std::chrono::duration<double>(Clock::now() - start).count()
            << std::endl;

  std::array<Vector, kQueries> queries;
  std::generate(queries.begin(), queries.end(), sample);
  std::vector<std::vector<Hit>> truth;
  truth.reserve(kQueries);
  const auto exact_start = Clock::now();
  for (const auto& query : queries) {
    truth.push_back(index.SearchExact(query, k));
  }
  std::cout << "exact qps="
            << kQueries / std::chrono::duration<double>(Clock::now() - exact_start).count()
            << std::endl;
  for (size_t ef : {10, 32, 64, 128}) {
    size_t matches = 0;
    Clock::duration elapsed{};
    for (size_t i = 0; i < queries.size(); ++i) {
      const auto before = Clock::now();
      const auto hits = index.Search(queries[i], k, ef);
      elapsed += Clock::now() - before;
      for (const auto& hit : hits) {
        matches += std::any_of(truth[i].begin(), truth[i].end(),
                               [&](Hit other) { return other.label == hit.label; });
      }
    }
    std::cout << "ef_search=" << ef << " recall@10=" << matches / double(kQueries * k)
              << " qps=" << kQueries / std::chrono::duration<double>(elapsed).count() << std::endl;
  }
}
}  // namespace

int main() {
  Run(devsupport::engine::Metric::kL2);
  Run(devsupport::engine::Metric::kInnerProduct);
}
