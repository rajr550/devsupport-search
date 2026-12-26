"""Export deterministic ANN-Benchmarks prefixes and single-thread FAISS comparisons."""

import argparse
import struct
import time
from pathlib import Path

import faiss
import h5py

parser = argparse.ArgumentParser()
parser.add_argument("--limit", type=int, default=10000)
parser.add_argument("--queries", type=int, default=300)
parser.add_argument("--export-only", action="store_true")
parser.add_argument("--threads", type=int, default=1)
args = parser.parse_args()
faiss.omp_set_num_threads(args.threads)
for file in sorted(Path("data/ann").glob("*.hdf5")):
    with h5py.File(file, "r") as ds:
        train = ds["train"][: args.limit].astype("<f4")
        queries = ds["test"][: args.queries].astype("<f4")
    ip = "angular" in file.name
    if ip:
        faiss.normalize_L2(train)
        faiss.normalize_L2(queries)
    n, d = train.shape
    metric = faiss.METRIC_INNER_PRODUCT if ip else faiss.METRIC_L2
    exact = faiss.IndexFlat(d, metric)
    exact.add(train)
    truth = exact.search(queries, 10)[1].astype("<u4")
    del exact
    output = (
        file.with_suffix(".bin") if args.limit == 10000 else file.with_suffix(f".{args.limit}.bin")
    )
    with output.open("wb") as f:
        f.write(struct.pack("<IIII", n, d, len(queries), ip))
        for arr in (train, queries, truth):
            arr.tofile(f)
    if args.export_only:
        print("exported", output, flush=True)
        continue
    model = faiss.IndexHNSWFlat(d, 16, metric)
    model.hnsw.efConstruction = 100
    start = time.perf_counter()
    model.add(train)
    build = time.perf_counter() - start
    for ef in (10, 32, 64, 128):
        model.hnsw.efSearch = ef
        start = time.perf_counter()
        found = model.search(queries, 10)[1]
        elapsed = time.perf_counter() - start
        recall = sum(len(set(a) & set(b)) for a, b in zip(found, truth, strict=True)) / truth.size
        print(file.stem, "faiss", ef, recall, len(queries) / elapsed, build, sep=",", flush=True)
