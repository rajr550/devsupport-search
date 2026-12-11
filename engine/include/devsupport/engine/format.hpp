#pragma once

#include <array>
#include <cstdint>

namespace devsupport::engine {

inline constexpr std::array<char, 8> kIndexMagic = {'H', 'N', 'S', 'W', 'I', 'D', 'X', '1'};
inline constexpr uint32_t kIndexFormatVersion = 1;

enum class Metric : uint8_t {
  kInnerProduct = 0,
  kL2 = 1,
};

struct IndexHeader {
  std::array<char, 8> magic = kIndexMagic;
  uint32_t format_version = kIndexFormatVersion;
  uint32_t dim = 0;
  uint32_t m = 16;
  uint32_t m0 = 32;
  uint32_t ef_construction = 200;
  uint8_t metric = static_cast<uint8_t>(Metric::kInnerProduct);
  std::array<uint8_t, 3> reserved0 = {0, 0, 0};
  uint64_t node_count = 0;
  uint32_t max_level = 0;
  uint32_t entry_point = 0;
  uint64_t last_applied_seqno = 0;
  uint64_t deleted_count = 0;
  uint32_t crc32c = 0;
  uint32_t reserved1 = 0;
};

static_assert(sizeof(IndexHeader) == 72, "IndexHeader must match the 72-byte on-disk layout");

bool HasValidMagicAndVersion(const IndexHeader& header);

}  // namespace devsupport::engine
