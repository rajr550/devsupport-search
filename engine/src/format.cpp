#include "devsupport/engine/format.hpp"

namespace devsupport::engine {

bool HasValidMagicAndVersion(const IndexHeader& header) {
  return header.magic == kIndexMagic && header.format_version == kIndexFormatVersion;
}

}  // namespace devsupport::engine
