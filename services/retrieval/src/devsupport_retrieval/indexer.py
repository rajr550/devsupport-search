"""Resumable batch worker. Postgres is authoritative, SQLite tracks completed side effects."""

import argparse
import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np
import psycopg
import tantivy

from devsupport_retrieval.bm25 import IndexRecord, _record_to_document, build_schema
from devsupport_retrieval.models import ROOT, embed
from devsupport_retrieval.vector import VectorClient

SQL = """
SELECT c.label,c.site,c.post_id,p.post_type,
       coalesce(p.title,q.title,''), c.text,
       coalesce(array_to_string(coalesce(p.tags,q.tags),' '),''),p.created_at
FROM chunks c JOIN posts p USING(site,post_id)
LEFT JOIN posts q ON q.site=p.site AND q.post_id=p.parent_id
WHERE c.status <> 'tombstoned' AND p.deleted_at IS NULL AND q.deleted_at IS NULL
 AND c.site=%s AND c.label>%s ORDER BY c.label LIMIT 512
"""


def staged_vectors(batch, db):
    # Quantization can depend on batch composition. Replay the exact bytes
    # after a crash between the vector and keyword commits.
    existing = dict(db.execute("SELECT label, vector FROM staged"))
    missing = [item for item in batch if item.label not in existing]
    if missing:
        output = embed([x.title + " " + x.body for x in missing])
        new = [(x.label, v.astype("<f4").tobytes()) for x, v in zip(missing, output, strict=True)]
        db.executemany("INSERT INTO staged VALUES (?,?)", new)
        db.commit()
        existing.update(new)
    return [(x.label, np.frombuffer(existing[x.label], dtype="<f4")) for x in batch]


def remove_label(idx, writer, label):
    # The Python binding infers a signed integer for a raw int term.
    # Parse against the unsigned label field to match the indexed term.
    writer.delete_documents_by_query(idx.parse_query(f"label:{int(label)}", ["label"]))


def sync(site, client, db, idx, writer, conn, limit):
    last = 0
    count = 0
    while True:
        rows = conn.execute(SQL, (site, last)).fetchall()
        if not rows:
            break
        last = rows[-1][0]
        db.executemany("INSERT INTO seen VALUES (?)", [(r[0],) for r in rows])
        known = {
            x[0]
            for x in db.execute(
                "SELECT label FROM done WHERE label BETWEEN ? AND ?", (rows[0][0], last)
            )
        }
        todo = [IndexRecord(*r) for r in rows if r[0] not in known]
        if limit:
            todo = todo[: limit - count]
        todo.sort(key=lambda x: len(x.body))
        for start in range(0, len(todo), 32):
            batch = todo[start : start + 32]
            client.insert(staged_vectors(batch, db))
            for item in batch:
                remove_label(idx, writer, item.label)
                writer.add_document(_record_to_document(item))
        if todo:
            writer.commit()
            db.executemany("INSERT INTO done VALUES (?,?)", [(r.label, site) for r in todo])
            db.executemany("DELETE FROM staged WHERE label=?", [(r.label,) for r in todo])
            count += len(todo)
            print(site, count, "inserted", last, "last label", flush=True)
        db.commit()
        if limit and count >= limit:
            return
    stale = db.execute(
        "SELECT label FROM done WHERE site=? AND label NOT IN (SELECT label FROM seen)", (site,)
    ).fetchall()
    for i in range(0, len(stale), 512):
        batch = stale[i : i + 512]
        client.delete([label for (label,) in batch])
        for (label,) in batch:
            remove_label(idx, writer, label)
        writer.commit()
        db.executemany("DELETE FROM done WHERE label=?", batch)
        db.commit()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sites", nargs="+", default=["devops"])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--watch", type=int, default=0)
    args = parser.parse_args()
    root = Path(os.getenv("INDEX_DIR", "data/live"))
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "progress.sqlite")
    db.executescript("""CREATE TABLE IF NOT EXISTS done(label INTEGER PRIMARY KEY,site TEXT);
        CREATE TABLE IF NOT EXISTS staged(label INTEGER PRIMARY KEY,vector BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS config(digest TEXT);
        CREATE TEMP TABLE seen(label INTEGER PRIMARY KEY);""")
    digest = json.loads((ROOT / "encoder" / "manifest.json").read_text())["sha256"]["model.onnx"]
    db.execute("INSERT INTO config SELECT ? WHERE NOT EXISTS(SELECT * FROM config)", (digest,))
    if db.execute("SELECT digest FROM config").fetchone()[0] != digest:
        raise ValueError("model change requires a fresh index directory and server")
    idx = tantivy.Index(build_schema(), path=str(root), reuse=True)
    client = VectorClient()
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        while True:
            writer = idx.writer(num_threads=1)
            stats = client.stats()
            if (
                stats.nodes - stats.deleted < db.execute("SELECT count(*) FROM done").fetchone()[0]
                or idx.searcher().num_docs == 0
            ):
                db.execute("DELETE FROM done")
            db.execute("DELETE FROM seen")
            for site in args.sites:
                sync(site, client, db, idx, writer, conn, args.limit)
            writer.wait_merging_threads()
            idx.reload()
            db.commit()
            if stats.last_applied_seqno != client.stats().last_applied_seqno:
                print("Snapshot", client.snapshot(), flush=True)
            if not args.watch:
                break
            time.sleep(args.watch)


if __name__ == "__main__":
    main()
