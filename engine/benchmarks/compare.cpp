#include <hnswlib/hnswlib.h>
#include <sys/resource.h>

#include <chrono>
#include <fstream>
#include <iostream>

#include "devsupport/engine/hnsw.hpp"

using Clock = std::chrono::steady_clock;
int main(int argc, char** argv) {
  if (argc != 3) return 2;
  std::ifstream f(argv[1], std::ios::binary);
  f.exceptions(std::ios::badbit | std::ios::failbit);
  uint32_t n, d, q, ip;
  auto read = [&](auto& x) { f.read(reinterpret_cast<char*>(&x), sizeof(x)); };
  read(n);
  read(d);
  read(q);
  read(ip);
  std::vector<float> data((n + q) * size_t(d));
  f.read(reinterpret_cast<char*>(data.data()), data.size() * 4);
  std::vector<uint32_t> truth(q * 10);
  f.read(reinterpret_cast<char*>(truth.data()), truth.size() * 4);
  auto row = [&](size_t i) { return std::span<const float>(data.data() + i * d, d); };
  const bool ours = std::string(argv[2]) == "custom";
  const auto start = Clock::now();
  hnswlib::L2Space l2(d);
  hnswlib::InnerProductSpace dot(d);
  hnswlib::SpaceInterface<float>* space = &l2;
  if (ip) space = &dot;
  std::unique_ptr<hnswlib::HierarchicalNSW<float>> ref;
  using namespace devsupport::engine;
  HnswIndex engine(d, ip ? Metric::kInnerProduct : Metric::kL2, 16, 100);
  if (!ours) ref = std::make_unique<hnswlib::HierarchicalNSW<float>>(space, n, 16, 100, 42);
  for (unsigned i = 0; i < n; i++) {
    if (i && i % 100000 == 0) std::cerr << argv[2] << " " << i << "/" << n << std::endl;
    if (ours)
      engine.Insert(i, row(i));
    else
      ref->addPoint(row(i).data(), i);
  }
  double build = std::chrono::duration<double>(Clock::now() - start).count();
  for (auto ef : {10, 32, 64, 128}) {
    if (!ours) ref->setEf(ef);
    int matches = 0;
    auto begin = Clock::now();
    for (unsigned i = 0; i < q; i++) {
      auto check = [&](uint64_t label) {
        auto it = truth.begin() + i * 10;
        matches += std::find(it, it + 10, label) != it + 10;
      };
      if (ours) {
        for (auto& hit : engine.Search(row(n + i), 10, ef)) check(hit.label);
      } else {
        auto hits = ref->searchKnn(row(n + i).data(), 10);
        while (!hits.empty()) {
          check(hits.top().second);
          hits.pop();
        }
      }
    }
    auto elapsed = std::chrono::duration<double>(Clock::now() - begin).count();
    struct rusage rss {};
    getrusage(RUSAGE_SELF, &rss);
    std::cout << argv[1] << "," << argv[2] << "," << ef << "," << matches / (10.0 * q) << ","
              << q / elapsed << "," << build << "," << rss.ru_maxrss << std::endl;
  }
}
