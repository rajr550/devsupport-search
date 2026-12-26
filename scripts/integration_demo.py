"""Simulate a lost vector acknowledgement and a later delete in isolation."""

import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

import grpc
import psycopg
import tantivy

from devsupport_retrieval import indexer, search
from devsupport_retrieval.vector import VectorClient


def run(root, client, conn):
    conn.execute("CREATE TEMP TABLE posts (LIKE public.posts INCLUDING DEFAULTS)")
    conn.execute("CREATE TEMP TABLE chunks (LIKE public.chunks)")
    conn.execute("""INSERT INTO posts(site,post_id,post_type,title,body_html,created_at)
            VALUES ('devops',42,1,'Docker network isolation','demo',now())""")
    conn.execute("""INSERT INTO chunks(label,site,post_id,chunk_id,version,chunk_idx,text,
            content_hash,token_count,embed_model,index_version,status)
            VALUES (101,'devops',42,'fixture',1,0,'Use an isolated Docker network.',
            'demo',6,'fixture',1,'pending')""")
    idx = tantivy.Index(indexer.build_schema())
    db = sqlite3.connect(Path(root) / "demo.sqlite")
    db.executescript("""
        CREATE TABLE done(label INTEGER PRIMARY KEY,site TEXT);
        CREATE TABLE staged(label INTEGER PRIMARY KEY,vector BLOB);
        CREATE TEMP TABLE seen(label INTEGER PRIMARY KEY);""")

    class LostAck:
        def insert(self, records):
            client.insert(records)
            raise ConnectionError("lost acknowledgement")

    def sync(service):
        db.execute("DELETE FROM seen")
        writer = idx.writer(num_threads=1)
        try:
            indexer.sync("devops", service, db, idx, writer, conn, None)
        finally:
            writer.wait_merging_threads()
        idx.reload()

    try:
        sync(LostAck())
    except ConnectionError:
        db.rollback()
    assert client.stats().nodes == 1 and idx.searcher().num_docs == 0
    sync(client)
    assert client.stats().nodes == 1 and idx.searcher().num_docs == 1
    assert client.snapshot() == 1
    ranked = search.fuse([], client.search(search.embed(["docker network"])[0], 1))
    assert search.hydrate(conn, ranked, None, [], None)[0]["post_id"] == 42
    conn.execute("UPDATE pg_temp.chunks SET status='tombstoned' WHERE label=101")
    assert not search.hydrate(conn, ranked, None, [], None)
    sync(client)
    db.close()
    print(client.stats(), "keyword documents", idx.searcher().num_docs)
    assert client.stats().deleted == 1 and idx.searcher().num_docs == 0
    print("PASS lost ack, retry, snapshot, hydration and tombstone reconciliation")


if __name__ == "__main__":
    cid = subprocess.check_output(
        ["docker", "run", "--rm", "-d", "-p", "127.0.0.1::50051", "devsupport-engine:local"],
        text=True,
    ).strip()
    try:
        host = subprocess.check_output(["docker", "port", cid, "50051/tcp"], text=True).strip()
        client = VectorClient(host)
        grpc.channel_ready_future(client.channel).result(timeout=10)
        with (
            tempfile.TemporaryDirectory() as root,
            psycopg.connect(os.environ["DATABASE_URL"]) as c,
        ):
            run(root, client, c)
            c.rollback()
    finally:
        subprocess.run(["docker", "stop", cid], check=True)
