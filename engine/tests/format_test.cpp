#include "devsupport/engine/format.hpp"

#include <cstddef>

#include <gtest/gtest.h>

namespace devsupport::engine {
namespace {

TEST(FormatTest, HeaderLayoutMatchesSpec) {
  EXPECT_EQ(sizeof(IndexHeader), 72U);
  EXPECT_EQ(offsetof(IndexHeader, magic), 0U);
  EXPECT_EQ(offsetof(IndexHeader, format_version), 8U);
  EXPECT_EQ(offsetof(IndexHeader, dim), 12U);
  EXPECT_EQ(offsetof(IndexHeader, metric), 28U);
  EXPECT_EQ(offsetof(IndexHeader, node_count), 32U);
  EXPECT_EQ(offsetof(IndexHeader, crc32c), 64U);
}

TEST(FormatTest, DefaultHeaderHasValidMagicAndVersion) {
  IndexHeader header;
  EXPECT_TRUE(HasValidMagicAndVersion(header));

  header.magic[0] = 'X';
  EXPECT_FALSE(HasValidMagicAndVersion(header));
}

}  // namespace
}  // namespace devsupport::engine
