#include "devsupport/engine/durable.hpp"

#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cstring>
#include <fstream>
#include <map>
#include <mutex>
#include <stdexcept>
#include <unordered_set>

namespace devsupport::engine {
namespace fs = std::filesystem;
namespace {
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);
using Bytes = std::vector<char>;
void Require(bool ok) {
  if (!ok) throw std::runtime_error("index I/O failure or invalid persistent data");
}
uint32_t Crc(std::span<const char> data) {
  static const auto table = [] {
    std::array<uint32_t, 256> t{};
    for (uint32_t i = 0; i < 256; i++) {
      uint32_t c = i;
      for (int j = 0; j < 8; j++) c = (c >> 1) ^ ((c & 1) ? 0x82f63b78U : 0);
      t[i] = c;
    }
    return t;
  }();
  uint32_t c = ~0u;
  for (unsigned char b : data) c = table[(c ^ b) & 255] ^ (c >> 8);
  return ~c;
}
template <class T>
void Add(Bytes& b, const T& val) {
  const auto pos = b.size();
  b.resize(pos + sizeof(T));
  std::memcpy(b.data() + pos, &val, sizeof(T));
}
struct Reader {
  std::span<const char> bytes;
  template <class T>
  T Next() {
    Require(bytes.size() >= sizeof(T));
    T v;
    std::memcpy(&v, bytes.data(), sizeof(T));
    bytes = bytes.subspan(sizeof(T));
    return v;
  }
};
void Write(int fd, std::span<const char> b) {
  while (!b.empty()) {
    auto n = write(fd, b.data(), b.size());
    if (n < 0 && errno == EINTR) continue;
    Require(n > 0);
    b = b.subspan(n);
  }
}
void Save(const fs::path& path, std::span<const char> b, bool checksum = true) {
  int fd = open(path.c_str(), O_CREAT | O_TRUNC | O_WRONLY | O_CLOEXEC, 0600);
  Require(fd >= 0);
  try {
    Write(fd, b);
    if (checksum) {
      auto crc = Crc(b);
      Write(fd, {reinterpret_cast<const char*>(&crc), 4});
    }
    Require(fsync(fd) == 0);
  } catch (...) {
    close(fd);
    throw;
  }
  Require(close(fd) == 0);
}
void Sync(const fs::path& dir) {
  int fd = open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  Require(fd >= 0);
  int rc = fsync(fd);
  close(fd);
  Require(rc == 0);
}
Bytes Read(const fs::path& path, bool checksum = true) {
  Bytes b(fs::file_size(path));
  std::ifstream in(path, std::ios::binary);
  Require(bool(in.read(b.data(), b.size())));
  if (checksum) {
    Require(b.size() >= 4);
    uint32_t crc;
    std::memcpy(&crc, b.data() + b.size() - 4, 4);
    b.resize(b.size() - 4);
    Require(Crc(b) == crc);
  }
  return b;
}
void Record(Bytes& batch, uint64_t seq, uint64_t label, std::span<const float> values) {
  Bytes body;
  Add(body, uint8_t(values.empty() ? 2 : 1));
  Add(body, seq);
  Add(body, label);
  if (!values.empty()) {
    Add(body, uint32_t(values.size()));
    auto p = reinterpret_cast<const char*>(values.data());
    body.insert(body.end(), p, p + values.size_bytes());
  }
  Add(batch, uint32_t(body.size()));
  Add(batch, Crc(body));
  batch.insert(batch.end(), body.begin(), body.end());
}
}  // namespace

static std::map<uint64_t, fs::path> Segments(const fs::path& root) {
  std::map<uint64_t, fs::path> paths;
  for (auto& entry : fs::directory_iterator(root)) {
    auto name = entry.path().filename().string();
    if (!name.starts_with("sealed-") || !name.ends_with(".wal")) continue;
    auto digits = name.substr(7, name.size() - 11);
    Require(!digits.empty() && digits.find_first_not_of("0123456789") == std::string::npos);
    Require(paths.emplace(std::stoull(digits), entry.path()).second);
  }
  return paths;
}

DurableIndex::DurableIndex(fs::path root, uint32_t dim, Metric metric, uint64_t segment_bytes)
    : root_(std::move(root)), index_(dim, metric), segment_bytes_(segment_bytes) {
  if (dim > 65536) throw std::invalid_argument("dimension too large");
  fs::create_directories(root_);
  lock_fd_ = open((root_ / "writer.lock").c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
  Require(lock_fd_ >= 0);
  try {
    Require(flock(lock_fd_, LOCK_EX | LOCK_NB) == 0);
    fd_ = open((root_ / "active.wal").c_str(), O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
    Require(fd_ >= 0);
    Require(flock(fd_, LOCK_EX | LOCK_NB) == 0);
    const auto config = std::to_string(dim) + " " + std::to_string(int(metric));
    if (!fs::exists(root_ / "config")) {
      Require(!fs::exists(root_ / "CURRENT") && fs::file_size(root_ / "active.wal") == 0);
      Save(root_ / "config.tmp", config);
      fs::rename(root_ / "config.tmp", root_ / "config");
    }
    auto b = Read(root_ / "config");
    Require(std::string(b.begin(), b.end()) == config);
    Sync(root_);
    if (fs::exists(root_ / "CURRENT")) {
      const auto current = Read(root_ / "CURRENT");
      const std::string name(current.begin(), current.end());
      Require(name.starts_with("snap-") &&
              name.find_first_not_of("0123456789c", 5) == std::string::npos);
      Load(root_ / name);
      auto expected = "snap-" + std::to_string(seq_);
      Require(name == expected || name == expected + "c");
    }
    for (auto& [end, path] : Segments(root_)) {
      if (end <= seq_) continue;
      Replay(path, false);
      Require(seq_ == end);
    }
    Replay(root_ / "active.wal", true);
  } catch (...) {
    if (fd_ >= 0) close(fd_);
    close(lock_fd_);
    throw;
  }
}
DurableIndex::~DurableIndex() {
  close(fd_);
  close(lock_fd_);
}
void DurableIndex::Check() const {
  if (failed_) throw std::runtime_error("restart required after write failure");
}

void DurableIndex::Replay(const fs::path& file, bool active) {
  std::ifstream in(file, std::ios::binary);
  Require(bool(in));
  uint64_t offset = 0;
  const auto size = fs::file_size(file);
  while (offset < size) {
    if (size - offset < 8) break;
    uint32_t len, crc;
    Require(bool(in.read(reinterpret_cast<char*>(&len), 4).read(reinterpret_cast<char*>(&crc), 4)));
    Require(len == 17 || len == 21 + 4 * index_.store_.dim_);
    if (size - offset - 8 < len) break;
    Bytes body(len);
    Require(bool(in.read(body.data(), len)));
    if (Crc(body) != crc) {
      Require(offset + 8 + len == size);
      break;
    }
    Reader r{body};
    auto type = r.Next<uint8_t>();
    auto seq = r.Next<uint64_t>();
    auto label = r.Next<uint64_t>();
    if (seq > seq_) {
      Require(seq == seq_ + 1);
      if (type == 1) {
        auto dim = r.Next<uint32_t>();
        Require(dim == index_.store_.dim_ && r.bytes.size() == dim * 4);
        std::vector<float> v(dim);
        std::memcpy(v.data(), r.bytes.data(), dim * 4);
        Require(!retired_.contains(label) && index_.Insert(label, v));
      } else {
        Require(type == 2 && r.bytes.empty() && index_.Delete(label));
      }
      seq_ = seq;
    }
    offset += 8 + len;
  }
  if (!active) {
    Require(offset == size);
    return;
  }
  if (offset != size) Require(ftruncate(fd_, offset) == 0);
  Require(fsync(fd_) == 0);
}

void DurableIndex::Rotate() {
  const auto active = root_ / "active.wal";
  const auto sealed = root_ / ("sealed-" + std::to_string(seq_) + ".wal");
  Require(!fs::exists(sealed));
  fs::rename(active, sealed);
  Sync(root_);
  close(fd_);
  fd_ = open(active.c_str(), O_RDWR | O_APPEND | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
  Require(fd_ >= 0 && flock(fd_, LOCK_EX | LOCK_NB) == 0);
  Sync(root_);
}

uint64_t DurableIndex::Commit(std::span<const Item> items, std::span<const uint64_t> deletes) {
  std::unique_lock lock(gate_);
  Check();
  auto& store = index_.store_;
  Bytes batch;
  auto seq = seq_;
  std::unordered_set<uint64_t> seen;
  for (auto& item : items) {
    auto v = store.Prepare(item.values);
    if (retired_.contains(item.label)) throw std::invalid_argument("label retired");
    if (!seen.insert(item.label).second) throw std::invalid_argument("duplicate in batch");
    if (store.ids_.contains(item.label)) {
      if (!store.Contains(item.label) || !std::ranges::equal(v, store.Get(item.label)))
        throw std::invalid_argument("label already used");
      continue;
    }
    Record(batch, ++seq, item.label, item.values);
  }
  for (auto label : deletes)
    if (store.Contains(label) && seen.insert(label).second) Record(batch, ++seq, label, {});
  if (seq == seq_) return seq_;
  // Acknowledgement is per RPC batch. Never serve a partially applied write.
  failed_ = true;
  Write(fd_, batch);
  Require(fsync(fd_) == 0);
  for (auto& item : items) index_.Insert(item.label, item.values);
  for (auto label : deletes) index_.Delete(label);
  seq_ = seq;
  if (segment_bytes_ && fs::file_size(root_ / "active.wal") >= segment_bytes_) Rotate();
  failed_ = false;
  return seq_;
}
uint64_t DurableIndex::Insert(std::span<const Item> items) { return Commit(items, {}); }
uint64_t DurableIndex::Delete(std::span<const uint64_t> labels) { return Commit({}, labels); }
std::pair<std::vector<Hit>, uint64_t> DurableIndex::Search(std::span<const float> q, size_t k,
                                                           size_t ef) const {
  std::shared_lock lock(gate_);
  Check();
  return {index_.Search(q, k, ef), seq_};
}
Stats DurableIndex::GetStats() const {
  std::shared_lock lock(gate_);
  Check();
  auto& s = index_.store_;
  return {s.rows_.size(), s.deleted_, seq_, s.dim_};
}

std::pair<std::string, uint64_t> DurableIndex::Snapshot() {
  std::unique_lock lock(gate_);
  Check();
  return Publish(false);
}

uint64_t DurableIndex::Compact() {
  std::shared_lock read(gate_);
  Check();
  auto& old = index_.store_;
  if (!old.deleted_) return seq_;
  const auto base = seq_;
  HnswIndex fresh(old.dim_, old.metric_);
  auto retired = retired_;
  for (size_t i = 0; i < old.rows_.size(); ++i) {
    auto row = old.rows_[i];
    if (row.deleted) {
      retired.insert(row.label);
      continue;
    }
    fresh.Insert(row.label, old.Vector(i));
    // Keep the exact stored coordinates for idempotent byte-for-byte retries.
    std::ranges::copy(old.Vector(i), fresh.store_.values_.end() - old.dim_);
  }
  read.unlock();
  std::unique_lock write(gate_);
  Check();
  Require(seq_ == base);
  failed_ = true;
  std::swap(index_.store_, fresh.store_);
  index_.graph_.swap(fresh.graph_);
  index_.entry_ = fresh.entry_;
  index_.max_level_ = fresh.max_level_;
  retired_.swap(retired);
  Publish(true);
  failed_ = false;
  return seq_;
}

std::pair<std::string, uint64_t> DurableIndex::Publish(bool compact) {
  auto name = "snap-" + std::to_string(seq_);
  if (compact) name += "c";
  if (!compact && fs::exists(root_ / "CURRENT")) {
    const auto raw = Read(root_ / "CURRENT");
    if (std::string(raw.begin(), raw.end()) == name + "c") name += "c";
  }
  const auto tmp = root_ / ".staging";
  const auto dest = root_ / name;
  auto& s = index_.store_;
  if (!fs::exists(dest)) {
    fs::create_directories(tmp);
    IndexHeader h;
    h.dim = s.dim_;
    h.metric = uint8_t(s.metric_);
    h.node_count = s.rows_.size();
    h.deleted_count = s.deleted_;
    h.entry_point = index_.entry_;
    h.max_level = index_.max_level_;
    h.last_applied_seqno = seq_;
    auto raw = reinterpret_cast<const char*>(&h);
    h.crc32c = Crc({raw, 64});
    Save(tmp / "header.bin", {raw, sizeof(h)});
    Save(tmp / "vectors.bin",
         {reinterpret_cast<const char*>(s.values_.data()), s.values_.size() * 4});
    Bytes labels, base, upper(h.node_count * 8);
    for (size_t i = 0; i < h.node_count; i++) {
      auto& layers = index_.graph_[i];
      Add(labels, s.rows_[i].label);
      Add(labels, uint8_t(layers.size() - 1));
      Add(labels, uint8_t(s.rows_[i].deleted));
      labels.resize(labels.size() + 6);
      if (layers.size() > 1) {
        uint64_t pos = upper.size();
        std::memcpy(upper.data() + 8 * i, &pos, 8);
      }
      for (size_t l = 0; l < layers.size(); l++) {
        auto& b = l ? upper : base;
        Add(b, uint32_t(layers[l].size()));
        for (auto id : layers[l]) Add(b, id);
        if (!l) b.resize(b.size() + 4 * (h.m0 - layers[l].size()));
      }
    }
    Save(tmp / "labels.bin", labels);
    Save(tmp / "level0.bin", base);
    Save(tmp / "upper.bin", upper);
    Bytes retired;
    for (auto label : retired_) Add(retired, label);
    Save(tmp / "retired.bin", retired);
    Save(tmp / "retired.required", "v1");
    Sync(tmp);
    fs::rename(tmp, dest);
    Sync(root_);
  }
  const auto pointer = root_ / "CURRENT";
  std::string previous;
  if (fs::exists(pointer)) {
    auto old = Read(pointer);
    previous.assign(old.begin(), old.end());
  }
  Save(root_ / "CURRENT.tmp", name);
  fs::rename(root_ / "CURRENT.tmp", pointer);
  Sync(root_);
  Require(ftruncate(fd_, 0) == 0 && fsync(fd_) == 0);
  for (auto& [end, path] : Segments(root_))
    if (end <= seq_) fs::remove(path);
  Sync(root_);
  if (!previous.empty() && previous != name && previous.starts_with("snap-") &&
      previous.find_first_not_of("0123456789c", 5) == std::string::npos) {
    fs::remove(root_ / previous / "retired.bin");
    fs::remove(root_ / previous / "retired.required");
    for (auto file : {"header.bin", "vectors.bin", "labels.bin", "level0.bin", "upper.bin"})
      fs::remove(root_ / previous / file);
    fs::remove(root_ / previous);
  }
  return {name, seq_};
}

void DurableIndex::Load(const fs::path& dir) {
  if (fs::exists(dir / "retired.required") || fs::exists(dir / "retired.bin") ||
      dir.string().ends_with("c")) {
    auto raw = Read(dir / "retired.bin");
    Reader r{raw};
    while (!r.bytes.empty()) Require(retired_.insert(r.Next<uint64_t>()).second);
  }
  auto header = Read(dir / "header.bin");
  Require(header.size() == sizeof(IndexHeader));
  auto h = Reader{header}.Next<IndexHeader>();
  auto& s = index_.store_;
  Require(HasValidMagicAndVersion(h) && Crc({header.data(), 64}) == h.crc32c && h.dim == s.dim_ &&
          h.metric == uint8_t(s.metric_) && h.m == index_.m_ && h.m0 == 2 * h.m &&
          h.ef_construction == index_.ef_construction_);
  Require(h.node_count <= UINT32_MAX && h.max_level <= 53 &&
          (h.node_count == 0 || h.entry_point < h.node_count));
  {
    auto v = Read(dir / "vectors.bin");
    Require(v.size() == h.node_count * h.dim * 4);
    s.values_.resize(v.size() / 4);
    if (!v.empty()) std::memcpy(s.values_.data(), v.data(), v.size());
  }
  auto labels = Read(dir / "labels.bin"), base = Read(dir / "level0.bin"),
       upper = Read(dir / "upper.bin");
  Require(labels.size() == 16 * h.node_count && base.size() == h.node_count * 4 * (1 + h.m0) &&
          upper.size() >= 8 * h.node_count);
  Reader lr{labels}, br{base}, offsets{upper},
      ur{std::span<const char>(upper).subspan(8 * h.node_count)};
  for (uint32_t i = 0; i < h.node_count; i++) {
    auto label = lr.Next<uint64_t>();
    auto level = lr.Next<uint8_t>();
    auto deleted = lr.Next<uint8_t>();
    lr.bytes = lr.bytes.subspan(6);
    Require(level == index_.Level(label) && level <= h.max_level && deleted <= 1 &&
            s.ids_.emplace(label, i).second);
    s.rows_.push_back({label, bool(deleted)});
    s.deleted_ += deleted;
    Require(offsets.Next<uint64_t>() == (level ? upper.size() - ur.bytes.size() : 0));
    auto& layers = index_.graph_.emplace_back(level + 1);
    for (uint32_t l = 0; l <= level; l++) {
      auto& r = l ? ur : br;
      auto n = r.Next<uint32_t>();
      Require(n <= (l ? h.m : h.m0));
      for (uint32_t j = 0; j < n; j++) {
        auto id = r.Next<uint32_t>();
        Require(id < h.node_count && id != i && static_cast<uint8_t>(labels[id * 16ULL + 8]) >= l);
        layers[l].push_back(id);
      }
      if (!l) br.bytes = br.bytes.subspan(4 * (h.m0 - n));
    }
  }
  Require(ur.bytes.empty() && h.deleted_count == s.deleted_ &&
          (!h.node_count || index_.graph_[h.entry_point].size() == h.max_level + 1));
  index_.max_level_ = h.max_level;
  index_.entry_ = h.entry_point;
  seq_ = h.last_applied_seqno;
}
}  // namespace devsupport::engine
