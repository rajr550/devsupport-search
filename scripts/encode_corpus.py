"""Resumable offline embedding batches. No database writes or model downloads."""

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
import psycopg

from devsupport_retrieval import models
from devsupport_retrieval.indexer import SQL


def configure(device):
    if device == "cpu":
        return
    tok, _ = models.model("encoder")
    tok.enable_padding(pad_to_multiple_of=128)
    options = ort.SessionOptions()
    options.log_severity_level = 3
    options.enable_mem_pattern = False
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(models.ROOT / "encoder" / "model.onnx"),
        options,
        providers=[("DmlExecutionProvider", {"device_id": int(device)})],
    )
    if session.get_providers()[0] != "DmlExecutionProvider":
        raise RuntimeError("GPU unavailable")
    models.model = lambda name: (tok, session)


def generate(conn, site, root, limit):
    started = time.monotonic()
    cursor = 0
    count = 0
    for existing in sorted(root.glob(f"{site}-*.npz")):
        cursor = int(existing.stem.split("-")[1])
    print("Starting", site, "after", cursor, flush=True)
    while not (root / "PAUSE").exists():
        rows = conn.execute(SQL.replace("LIMIT 512", "LIMIT 2048"), (site, cursor)).fetchall()
        if not rows:
            (root / f"{site}.complete").write_text(str(cursor))
            print("Finished", site, cursor, flush=True)
            return
        cursor = rows[-1][0]
        rows.sort(key=lambda r: len(r[4]) + len(r[5]))
        vectors = []
        for start in range(0, len(rows), 32):
            if (root / "PAUSE").exists():
                return
            batch = rows[start : start + 32]
            if start % 512 == 0:
                print(site, "encoding", count + start, flush=True)
            values = models.embed([r[4] + " " + r[5] for r in batch])
            if not np.isfinite(values).all() or not np.allclose(
                np.linalg.norm(values, axis=1), 1, atol=0.001
            ):
                raise ValueError("Invalid embedding")
            vectors.append(values)
        output = root / f"{site}-{cursor:020}.npz"
        tmp = output.with_suffix(".partial")
        with tmp.open("wb") as f:
            np.savez(
                f,
                labels=np.array([r[0] for r in rows], dtype=np.int64),
                vectors=np.vstack(vectors).astype("<f4"),
            )
        tmp.replace(output)
        count += len(rows)
        print(
            site,
            count,
            cursor,
            round(count / (time.monotonic() - started), 1),
            "vectors/s",
            flush=True,
        )
        if limit and count >= limit:
            return


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--device", default="cpu")
    p.add_argument("--sites", nargs="+", default=["devops", "unix"])
    p.add_argument("--limit", type=int)
    args = p.parse_args()
    ort.disable_telemetry_events()
    configure(args.device)
    digest = json.loads((models.ROOT / "encoder" / "manifest.json").read_text())["sha256"][
        "model.onnx"
    ]
    root = Path("data/encoded") / digest
    root.mkdir(exist_ok=True, parents=True)
    for site in args.sites:
        for attempt in range(20):
            if (root / "PAUSE").exists():
                break
            try:
                with psycopg.connect(
                    os.environ["DATABASE_URL"], autocommit=True, connect_timeout=5
                ) as conn:
                    generate(conn, site, root, args.limit)
                break
            except (psycopg.OperationalError, OSError) as error:
                if attempt == 19:
                    raise
                print("Retrying from saved batches", type(error).__name__, flush=True)
                time.sleep(min(60, 2**attempt))
