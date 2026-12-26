"""Stream immutable embedding files into the live engine, retrying by label."""

import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np
import psycopg

from devsupport_retrieval.models import ROOT
from devsupport_retrieval.vector import VectorClient


def import_file(file, client, db, pg):
    site = file.name.split("-")[0]
    if site not in {"devops", "unix"}:
        raise ValueError("Invalid source")
    with np.load(file, allow_pickle=False) as data:
        labels = data["labels"].tolist()
        vectors = data["vectors"]
    if vectors.shape != (len(labels), 384) or not np.isfinite(vectors).all():
        raise ValueError("Invalid file")
    valid = {
        r[0]
        for r in pg.execute(
            """SELECT c.label FROM chunks c JOIN posts p USING(site,post_id)
        WHERE c.label=ANY(%s) AND c.site=%s AND p.deleted_at IS NULL
        AND c.status <> 'tombstoned'""",
            (labels, site),
        )
    }
    known = {
        r[0]
        for r in db.execute(
            "SELECT label FROM done WHERE label BETWEEN ? AND ?", (min(labels), max(labels))
        )
    }
    todo = [(i, v) for i, v in zip(labels, vectors, strict=True) if i in valid and i not in known]
    for start in range(0, len(todo), 128):
        batch = todo[start : start + 128]
        client.insert(batch)
        db.executemany("INSERT INTO done VALUES (?,?)", [(i, site) for i, _ in batch])
        db.commit()
    db.execute("INSERT INTO imported VALUES (?)", (file.name,))
    db.commit()
    return len(todo)


def run():
    root = Path("data/live")
    if not (root / "meta.json").exists():
        raise FileNotFoundError("Build full keyword index first")
    digest = json.loads((ROOT / "encoder" / "manifest.json").read_text())["sha256"]["model.onnx"]
    folder = Path("data/encoded") / digest
    client = VectorClient()
    db = sqlite3.connect(root / "progress.sqlite")
    db.executescript("""CREATE TABLE IF NOT EXISTS done(label INTEGER PRIMARY KEY,site TEXT);
        CREATE TABLE IF NOT EXISTS config(digest TEXT);
        CREATE TABLE IF NOT EXISTS imported(name TEXT PRIMARY KEY);""")
    db.execute("INSERT INTO config SELECT ? WHERE NOT EXISTS(SELECT * FROM config)", (digest,))
    db.commit()
    if db.execute("SELECT digest FROM config").fetchone()[0] != digest:
        raise RuntimeError("Index model mismatch")
    s = client.stats()
    if s.nodes - s.deleted < db.execute("SELECT count(*) FROM done").fetchone()[0]:
        raise RuntimeError("Vector volume behind checkpoint")
    since_snapshot = 0
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as pg:
        while True:
            finished = all((folder / f"{site}.complete").exists() for site in ("devops", "unix"))
            done = {r[0] for r in db.execute("SELECT name FROM imported")}
            for file in sorted(folder.glob("*.npz")):
                if file.name in done:
                    continue
                n = import_file(file, client, db, pg)
                print(file.name, n, client.stats().nodes, flush=True)
                since_snapshot += n
                if since_snapshot >= 50000:
                    print("Checkpoint", client.snapshot(), flush=True)
                    since_snapshot = 0
            if finished:
                print("Complete", client.snapshot(), flush=True)
                break
            time.sleep(10)


if __name__ == "__main__":
    run()
