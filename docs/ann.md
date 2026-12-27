# Vector engine verification

Tests cover CRC rejection, torn tails, replay above a snapshot, exclusive process locking, retries, deletes, and 50 SIGKILL restarts under insert and snapshot workloads. These are native engine tests. A returned RPC batch has been synced. A crash can expose a prefix of an unacknowledged batch. Retry by immutable label. A corrupt middle record or snapshot blocks startup.

## ANN comparison

The expanded release passed 20 native tests. It adds coverage for compaction, segmented recovery and rejection of a truncated sealed segment. The sanitizer measurements below refer to the earlier 18-test suite.

All 18 native tests passed in the regular build and the combined AddressSanitizer and UndefinedBehaviorSanitizer build. The latter ran for 692 seconds. The concurrent search and insertion test passed separately under ThreadSanitizer. Crash tests use seed 931 and alternate between insertion and checkpoint workloads. The recovery assertions check the acknowledged sequence and all recovered labels. These are local measurements.

[ANN Benchmarks](https://ann-benchmarks.com/) first 10,000 train rows and first 300 test queries per dataset. M=16, construction width 100. Exact ground truth recomputed with FAISS Flat on each prefix. Cells give recall@10 / queries per second. Single pass on a shared laptop. Custom and hnswlib were single-thread Linux container runs including result comparisons. FAISS was one Windows CPU thread with batched queries excluding comparison time. Timing differences include these runtime differences.

| Corpus | ef | Custom | hnswlib | FAISS |
|---|---:|---:|---:|---:|
| SIFT |10|.922 / 15190|.881 / 90935|.885 / 4308|
| SIFT |32|.992 / 5433|.988 / 20618|.985 / 5223|
| SIFT |64|.998 / 4185|.998 / 15749|.997 / 5732|
| SIFT |128|.999 / 1443|1 / 7611|1 / 1768|
| GloVe |10|.643 / 14039|.630 / 77402|.629 / 20594|
| GloVe |32|.841 / 5124|.833 / 23362|.845 / 10015|
| GloVe |64|.926 / 3056|.919 / 14138|.918 / 5319|
| GloVe |128|.973 / 1522|.970 / 7713|.972 / 2379|

Build seconds for custom / hnswlib / FAISS were 4.33 / 0.78 / 1.86 for SIFT and 8.29 / 1.22 / 2.97 for GloVe. Peak process RSS including inputs was about 19 / 18 MiB and 16 / 16 MiB for custom / hnswlib. These prefix results do not establish million-scale performance.

## Reproduce on Linux

Put sift-128-euclidean.hdf5 and glove-100-angular.hdf5 from ANN Benchmarks in data/ann. Install numpy, faiss-cpu and h5py in Python and libhnswlib-dev in the build environment.

```sh
python engine/benchmarks/prepare.py --limit 10000 --queries 300
cmake -S engine -B engine/build -G Ninja -DBUILD_COMPARE=ON -DCMAKE_BUILD_TYPE=Release
cmake --build engine/build
ctest --test-dir engine/build --output-on-failure
for f in data/ann/*.bin; do
  engine/build/compare "$f" custom
  engine/build/compare "$f" hnswlib
done
```

Use `--limit 1000000 --queries 300 --threads 2` for the million-row inputs. Only run the C++ comparisons on the matching `*.1000000.bin` files. The last two C++ columns are build seconds and process peak RSS in KiB.

## Million-row results

Both SIFT-128 and GloVe-100 runs completed on a million rows with 300 test vectors each. Parameters were M=16 and construction width 100. Each cell gives recall@10 followed by queries per second, rounded to the nearest integer. The ground truth comes from an exhaustive search on the matching million rows.

| Dataset | Engine | ef 10 | ef 32 | ef 64 | ef 128 | Build (s) | Peak RSS (MiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SIFT | Custom | .7090 / 5,445 | .8993 / 2,061 | .9607 / 1,886 | .9847 / 930 | 1,263 | 1,270 |
| SIFT | hnswlib | .6677 / 10,510 | .8763 / 7,599 | .9510 / 5,292 | .9820 / 2,654 | 518 | 1,214 |
| SIFT | FAISS | .6713 / 10,542 | .8897 / 9,755 | .9497 / 5,601 | .9800 / 2,983 | 308 | Unmeasured |
| GloVe | Custom | .4397 / 3,639 | .6783 / 2,274 | .7727 / 1,163 | .8327 / 728 | 1,347 | 1,049 |
| GloVe | hnswlib | .4307 / 828 | .6460 / 5,010 | .7437 / 2,684 | .8283 / 1,317 | 1,026 | 996 |
| GloVe | FAISS | .4603 / 8,520 | .6600 / 7,301 | .7363 / 4,546 | .8027 / 2,238 | 285 | Unmeasured |

At ef 128 the custom engine recovered slightly more exact neighbors on both datasets. hnswlib and FAISS handled more queries per second. The recall differences are small and have no significance test. The GloVe hnswlib ef 10 timing is unusually slow even relative to its wider searches. Keep the observation and repeat timings on a dedicated machine before making speed claims.

The custom engine and hnswlib ran in single-thread Linux containers. FAISS used two CPU threads on Windows. Timing scopes differ as in the smaller experiment. Other workloads ran concurrently. Build times can include machine suspension. Peak RSS includes input data. These are in-process measurements, excluding the web service, network and durability overhead.

The raw records are local in `data/ann/faiss-full.log`, `data/ann/*.1000000.bin.custom.log` and `data/ann/*.1000000.bin.hnswlib.log`. The benchmark measures neighbor agreement on these two datasets. It does not establish relevance on the Stack Exchange questions.
