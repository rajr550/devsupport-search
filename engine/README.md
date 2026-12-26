# Vector search and persistence

Start with [distance.cpp](src/distance.cpp), [VectorStore::Search](src/vector_store.cpp),
then [HnswIndex::Search](src/hnsw.cpp). The graph and the exact scan share one array of
vectors, so differences in recall come from which nodes the graph visits.

## Build and verify

Use C++20, CMake and GoogleTest. CMake fetches GoogleTest if it is missing.

```sh
cmake -S engine -B engine/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build engine/build --target devsupport_engine_tests search_smoke
ctest --test-dir engine/build --output-on-failure
./engine/build/search_smoke
```

The smoke benchmark generates 1,000 32-dimensional vectors and 100 independent queries
with seed 17. It compares the top 10 labels with exact search at four search widths.
QPS excludes graph construction and recall calculation. This small synthetic test measures
neighbor retrieval, not relevance on Stack Exchange or performance on SIFT1M.

## Minimal example

```cpp
#include <array>
#include "devsupport/engine/hnsw.hpp"

int main() {
  using namespace devsupport::engine;
  HnswIndex index(2, Metric::kL2);
  index.Insert(5002, std::array<float, 2>{3, 4});
  index.Insert(5003, std::array<float, 2>{6, 8});
  const std::array<float, 2> query{3, 5};
  const auto hits = index.Search(query, 1);
  return hits.size() == 1 && hits[0].label == 5002 ? 0 : 1;
}
```

- Use the PostgreSQL chunk label as the external ID. Links use compact internal row IDs.
  Repeating an insert with the same stored vector returns false. A changed vector needs a
  new label. Deleted rows remain available to graph traversal and never appear in results.
- Larger scores rank first. Inner product mode normalizes inputs, giving cosine scores.
  L2 mode accepts zero vectors and returns negative squared Euclidean distance. Ties favor
  smaller labels among visited nodes. All inputs must have the configured dimension and
  finite coordinates.
- SearchExact scans every live row using a bounded heap. Search starts in a sparse upper
  layer, moves to closer neighbors, then explores the bottom layer with a candidate queue
  and a bounded result heap. Increasing ef_search generally trades speed for recall.
  Both k and ef_search must be positive. The effective search width is at least k.
  If the graph runs out of reachable live rows before filling the requested result
  count, search falls back to the exact scan.
- HnswIndex serializes writes and allows concurrent searches. A standalone VectorStore
  needs external synchronization. Those two classes are in-memory structures.
- On Linux, DurableIndex adds an exclusive directory lock, a synced write-ahead log
  and checksummed snapshots. Build with `-DBUILD_GRPC=ON` for the internal service.
  See [verification](../docs/ann.md) and [local setup](../docs/runbook.md).
