#pragma once

#include <compare>
#include <cstddef>
#include <cstdint>
#include <shared_mutex>
#include <span>
#include <vector>

#include "devsupport/engine/vector_store.hpp"

namespace devsupport::engine {

// One writer, concurrent readers. Exact and graph search share one copy of each vector.
class HnswIndex {
 public:
  HnswIndex(uint32_t dim, Metric metric, uint32_t m = 16, uint32_t ef_construction = 200,
            uint64_t seed = 42);
  bool Insert(uint64_t label, std::span<const float> vector);
  bool Delete(uint64_t label);
  size_t Size() const;
  std::vector<Hit> Search(std::span<const float> query, size_t k, size_t ef_search = 64) const;
  std::vector<Hit> SearchExact(std::span<const float> query, size_t k) const;

 private:
  friend class DurableIndex;
  using Links = std::vector<uint32_t>;
  struct Candidate {
    double cost;
    uint64_t label;
    uint32_t id;
    auto operator<=>(const Candidate&) const = default;
  };

  uint32_t Level(uint64_t label) const;
  Candidate Rank(std::span<const float> query, uint32_t id) const;
  Candidate Greedy(std::span<const float> query, Candidate start, uint32_t layer) const;
  std::vector<Candidate> Explore(std::span<const float> query, Candidate start, uint32_t layer,
                                 size_t ef, bool include_deleted) const;
  Links Select(std::span<const Candidate> sorted, size_t limit) const;

  mutable std::shared_mutex mutex_;
  VectorStore store_;
  uint32_t m_;
  uint32_t ef_construction_;
  uint64_t seed_;
  uint32_t entry_ = 0;
  uint32_t max_level_ = 0;
  std::vector<std::vector<Links>> graph_;  // [internal id][layer][neighbor]
};

}  // namespace devsupport::engine
