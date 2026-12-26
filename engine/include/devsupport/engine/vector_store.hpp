#pragma once

#include <cstddef>
#include <cstdint>
#include <span>
#include <unordered_map>
#include <vector>

#include "devsupport/engine/format.hpp"

namespace devsupport::engine {

struct Hit {
  uint64_t label;
  double score;  // Higher is better: cosine similarity or negative squared L2.
  bool operator==(const Hit&) const = default;
};

// Fixed-width rows with stable internal IDs. Callers synchronize writes against readers.
class VectorStore {
 public:
  VectorStore(uint32_t dim, Metric metric);

  // An identical retry is a no-op. Changed or deleted labels cannot be reused.
  bool Insert(uint64_t label, std::span<const float> vector);
  bool Delete(uint64_t label);
  bool Contains(uint64_t label) const;
  size_t Size() const { return rows_.size() - deleted_; }
  // Borrowed view, valid until the next write. Throws for missing or deleted labels.
  std::span<const float> Get(uint64_t label) const;

  // Exact top-k reference, with smaller labels winning ties.
  std::vector<Hit> Search(std::span<const float> query, size_t k) const;

 private:
  friend class HnswIndex;
  friend class DurableIndex;
  struct Row {
    uint64_t label;
    bool deleted;
  };

  std::vector<float> Prepare(std::span<const float> vector) const;
  std::span<const float> Vector(uint32_t id) const;
  double Score(std::span<const float> query, uint32_t id) const;

  uint32_t dim_;
  Metric metric_;
  std::vector<float> values_;
  std::vector<Row> rows_;
  std::unordered_map<uint64_t, uint32_t> ids_;
  size_t deleted_ = 0;
};

}  // namespace devsupport::engine
