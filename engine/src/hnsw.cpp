#include "devsupport/engine/hnsw.hpp"

#include <algorithm>
#include <cmath>
#include <functional>
#include <mutex>
#include <queue>
#include <stdexcept>
#include <utility>

namespace devsupport::engine {

HnswIndex::HnswIndex(uint32_t dim, Metric metric, uint32_t m, uint32_t ef_construction,
                     uint64_t seed)
    : store_(dim, metric), m_(m), ef_construction_(ef_construction), seed_(seed) {
  if (m < 2 || ef_construction < m) {
    throw std::invalid_argument("require ef_construction >= M >= 2");
  }
}

uint32_t HnswIndex::Level(uint64_t label) const {
  // SplitMix64 finalizer: level assignment depends only on the label and seed.
  uint64_t x = (label ^ seed_) + 0x9e3779b97f4a7c15ULL;
  x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
  x ^= x >> 31;
  const double u = static_cast<double>((x >> 11) + 1) * 0x1p-53;
  return static_cast<uint32_t>(-std::log(u) / std::log(m_));
}

HnswIndex::Candidate HnswIndex::Rank(std::span<const float> query, uint32_t id) const {
  return {-store_.Score(query, id), store_.rows_[id].label, id};
}

HnswIndex::Candidate HnswIndex::Greedy(std::span<const float> query, Candidate start,
                                       uint32_t layer) const {
  for (;;) {
    auto best = start;
    for (auto id : graph_[start.id][layer]) {
      best = std::min(best, Rank(query, id));
    }
    if (best.id == start.id) {
      return best;
    }
    start = best;
  }
}

std::vector<HnswIndex::Candidate> HnswIndex::Explore(std::span<const float> query, Candidate start,
                                                     uint32_t layer, size_t ef,
                                                     bool include_deleted) const {
  // Closest unexplored node first, worst retained result first.
  std::priority_queue<Candidate, std::vector<Candidate>, std::greater<>> frontier;
  std::priority_queue<Candidate> best;
  // Each search thread reuses a generation-stamped array across layers and queries.
  thread_local std::vector<uint32_t> visited;
  thread_local uint32_t generation = 0;
  if (visited.size() < graph_.size()) visited.resize(graph_.size());
  if (++generation == 0) {
    std::fill(visited.begin(), visited.end(), 0);
    generation = 1;
  }
  visited[start.id] = generation;
  frontier.push(start);
  if (include_deleted || !store_.rows_[start.id].deleted) {
    best.push(start);
  }
  while (!frontier.empty()) {
    const auto current = frontier.top();
    if (best.size() == ef && current.cost > best.top().cost) {
      break;
    }
    frontier.pop();
    for (auto id : graph_[current.id][layer]) {
      if (visited[id] == generation) {
        continue;
      }
      visited[id] = generation;
      const auto next = Rank(query, id);
      if (best.size() == ef && next.cost > best.top().cost) {
        continue;
      }
      frontier.push(next);
      if (include_deleted || !store_.rows_[id].deleted) {
        best.push(next);
        if (best.size() > ef) {
          best.pop();
        }
      }
    }
  }
  std::vector<Candidate> sorted(best.size());
  for (size_t i = sorted.size(); i > 0; --i) {
    sorted[i - 1] = best.top();
    best.pop();
  }
  return sorted;
}

HnswIndex::Links HnswIndex::Select(std::span<const Candidate> sorted, size_t limit) const {
  // Prefer diverse directions. Fill remaining slots with the closest skipped neighbors.
  Links selected;
  Links skipped;
  for (const auto& candidate : sorted) {
    const auto v = store_.Vector(candidate.id);
    if (std::any_of(selected.begin(), selected.end(),
                    [&](uint32_t other) { return -store_.Score(v, other) < candidate.cost; })) {
      skipped.push_back(candidate.id);
    } else {
      selected.push_back(candidate.id);
      if (selected.size() == limit) {
        return selected;
      }
    }
  }
  for (auto id : skipped) {
    if (selected.size() == limit) {
      break;
    }
    selected.push_back(id);
  }
  return selected;
}

bool HnswIndex::Insert(uint64_t label, std::span<const float> vector) {
  std::unique_lock lock(mutex_);
  if (!store_.Insert(label, vector)) {
    return false;
  }
  const auto id = static_cast<uint32_t>(graph_.size());
  const auto level = Level(label);
  const auto query = store_.Vector(id);
  // Stage reciprocal edges so allocation failure cannot leave a half-linked node.
  struct Update {
    uint32_t neighbor;
    uint32_t layer;
    Links links;
  };
  std::vector<Update> updates;
  try {
    std::vector<Links> links(level + 1);
    if (id != 0) {
      auto start = Rank(query, entry_);
      for (auto layer = max_level_; layer > level; --layer) {
        start = Greedy(query, start, layer);
      }
      for (auto layer = std::min(level, max_level_);; --layer) {
        auto candidates = Explore(query, start, layer, ef_construction_, true);
        start = candidates.front();
        links[layer] = Select(candidates, m_);
        const size_t capacity = layer == 0 ? 2ULL * m_ : m_;
        for (auto neighbor : links[layer]) {
          auto reverse = graph_[neighbor][layer];
          reverse.push_back(id);
          if (reverse.size() > capacity) {
            std::vector<Candidate> ranked;
            for (auto other : reverse) {
              ranked.push_back(Rank(store_.Vector(neighbor), other));
            }
            std::sort(ranked.begin(), ranked.end());
            reverse = Select(ranked, capacity);
          }
          updates.push_back({neighbor, layer, std::move(reverse)});
        }
        if (layer == 0) {
          break;
        }
      }
    }
    graph_.push_back(std::move(links));
  } catch (...) {
    store_.ids_.erase(label);
    store_.rows_.pop_back();
    store_.values_.resize(static_cast<size_t>(id) * store_.dim_);
    throw;
  }
  for (auto& update : updates) {
    graph_[update.neighbor][update.layer].swap(update.links);
  }
  if (level > max_level_) {
    max_level_ = level;
    entry_ = id;
  }
  return true;
}

bool HnswIndex::Delete(uint64_t label) {
  std::unique_lock lock(mutex_);
  return store_.Delete(label);
}

size_t HnswIndex::Size() const {
  std::shared_lock lock(mutex_);
  return store_.Size();
}

std::vector<Hit> HnswIndex::Search(std::span<const float> query, size_t k, size_t ef_search) const {
  std::shared_lock lock(mutex_);
  if (k == 0 || ef_search == 0) {
    throw std::invalid_argument("k and ef_search must be positive");
  }
  const auto prepared = store_.Prepare(query);
  if (store_.Size() == 0) {
    return {};
  }
  auto start = Rank(prepared, entry_);
  for (auto layer = max_level_; layer > 0; --layer) {
    start = Greedy(prepared, start, layer);
  }
  const auto candidates = Explore(prepared, start, 0, std::max(k, ef_search), false);
  // Reciprocal pruning can disconnect nodes, especially for repeated embeddings.
  // Return the requested count of live labels even when the graph runs out early.
  if (candidates.size() < std::min(k, store_.Size())) {
    return store_.Search(query, k);
  }
  std::vector<Hit> hits;
  for (const auto& candidate : candidates) {
    hits.push_back({candidate.label, -candidate.cost});
    if (hits.size() == k) {
      break;
    }
  }
  return hits;
}

std::vector<Hit> HnswIndex::SearchExact(std::span<const float> query, size_t k) const {
  std::shared_lock lock(mutex_);
  return store_.Search(query, k);
}

}  // namespace devsupport::engine
