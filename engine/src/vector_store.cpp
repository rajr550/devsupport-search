#include "devsupport/engine/vector_store.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <queue>
#include <stdexcept>
#include <utility>

#include "devsupport/engine/distance.hpp"

namespace devsupport::engine {

VectorStore::VectorStore(uint32_t dim, Metric metric) : dim_(dim), metric_(metric) {
  if (dim == 0 || (metric != Metric::kInnerProduct && metric != Metric::kL2)) {
    throw std::invalid_argument("invalid dimension or metric");
  }
}

std::vector<float> VectorStore::Prepare(std::span<const float> vector) const {
  if (vector.size() != dim_) {
    throw std::invalid_argument("wrong vector dimension");
  }
  std::vector<float> prepared(vector.begin(), vector.end());
  if (metric_ == Metric::kInnerProduct) {
    Normalize(prepared);
  } else {
    for (float x : prepared) {
      if (!std::isfinite(x)) {
        throw std::invalid_argument("non-finite coordinate");
      }
    }
  }
  return prepared;
}

std::span<const float> VectorStore::Vector(uint32_t id) const {
  return std::span<const float>(values_).subspan(static_cast<size_t>(id) * dim_, dim_);
}

bool VectorStore::Insert(uint64_t label, std::span<const float> vector) {
  const auto prepared = Prepare(vector);
  const auto existing = ids_.find(label);
  if (existing != ids_.end()) {
    const auto id = existing->second;
    if (!rows_[id].deleted && std::equal(prepared.begin(), prepared.end(), Vector(id).begin())) {
      return false;
    }
    throw std::invalid_argument("label already used");
  }
  if (rows_.size() >= std::numeric_limits<uint32_t>::max()) {
    throw std::length_error("internal ID space exhausted");
  }
  const auto id = static_cast<uint32_t>(rows_.size());
  const auto old_size = values_.size();
  values_.insert(values_.end(), prepared.begin(), prepared.end());
  try {
    rows_.push_back({label, false});
    ids_.emplace(label, id);
  } catch (...) {
    rows_.resize(id);
    values_.resize(old_size);
    throw;
  }
  return true;
}

bool VectorStore::Delete(uint64_t label) {
  const auto it = ids_.find(label);
  if (it == ids_.end() || rows_[it->second].deleted) {
    return false;
  }
  rows_[it->second].deleted = true;
  ++deleted_;
  return true;
}

bool VectorStore::Contains(uint64_t label) const {
  const auto it = ids_.find(label);
  return it != ids_.end() && !rows_[it->second].deleted;
}

std::span<const float> VectorStore::Get(uint64_t label) const {
  const auto id = ids_.at(label);
  if (rows_[id].deleted) {
    throw std::out_of_range("deleted label");
  }
  return Vector(id);
}

double VectorStore::Score(std::span<const float> query, uint32_t id) const {
  const auto row = Vector(id);
  return metric_ == Metric::kInnerProduct ? DotProduct(query, row) : -SquaredL2(query, row);
}

std::vector<Hit> VectorStore::Search(std::span<const float> query, size_t k) const {
  if (k == 0) {
    throw std::invalid_argument("k must be positive");
  }
  const auto prepared = Prepare(query);
  // Negate the score so the worst retained hit (largest label on ties) is on top.
  using Candidate = std::pair<double, uint64_t>;
  std::priority_queue<Candidate> best;
  for (uint32_t id = 0; id < rows_.size(); ++id) {
    if (rows_[id].deleted) {
      continue;
    }
    const Candidate candidate{-Score(prepared, id), rows_[id].label};
    if (best.size() == k) {
      if (candidate >= best.top()) {
        continue;
      }
      best.pop();
    }
    best.push(candidate);
  }

  std::vector<Hit> hits(best.size());
  for (size_t i = hits.size(); i > 0; --i) {
    const auto [cost, label] = best.top();
    hits[i - 1] = {label, -cost};
    best.pop();
  }
  return hits;
}

}  // namespace devsupport::engine
