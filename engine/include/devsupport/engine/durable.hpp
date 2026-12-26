#pragma once
#include <filesystem>
#include <string>
#include <unordered_set>
#include <utility>

#include "devsupport/engine/hnsw.hpp"

namespace devsupport::engine {
struct Stats {
  uint64_t nodes, deleted, seq;
  uint32_t dim;
};
struct Item {
  uint64_t label;
  std::vector<float> values;
};

class DurableIndex {
 public:
  DurableIndex(std::filesystem::path root, uint32_t dim, Metric metric,
               uint64_t segment_bytes = 64ULL << 20);
  ~DurableIndex();
  uint64_t Insert(std::span<const Item> items);
  uint64_t Delete(std::span<const uint64_t> labels);
  std::pair<std::vector<Hit>, uint64_t> Search(std::span<const float> query, size_t k,
                                               size_t ef) const;
  Stats GetStats() const;
  std::pair<std::string, uint64_t> Snapshot();
  uint64_t Compact();

 private:
  void Replay(const std::filesystem::path& file, bool active);
  std::pair<std::string, uint64_t> Publish(bool compact);
  void Rotate();
  void Load(const std::filesystem::path& dir);
  uint64_t Commit(std::span<const Item> items, std::span<const uint64_t> deletes);
  void Check() const;
  std::filesystem::path root_;
  HnswIndex index_;
  mutable std::shared_mutex gate_;
  uint64_t seq_ = 0;
  int fd_ = -1;
  int lock_fd_ = -1;
  uint64_t segment_bytes_;
  std::unordered_set<uint64_t> retired_;
  bool failed_ = false;
};
}  // namespace devsupport::engine
