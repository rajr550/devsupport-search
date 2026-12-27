"""Exercise cold start, interrupted acknowledgements and durable import progress."""

import importlib.util
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import grpc
import numpy as np
import pytest

source = Path(__file__).resolve().parents[3] / "scripts" / "import_vectors.py"
spec = importlib.util.spec_from_file_location("import_vectors", source)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class Unavailable(grpc.RpcError):
    def code(self):
        return grpc.StatusCode.UNAVAILABLE


def test_slow_recovery(monkeypatch):
    attempts = []
    monkeypatch.setattr(worker.time, "sleep", attempts.append)

    def stats():
        if len(attempts) < 16:
            raise Unavailable
        return SimpleNamespace(dim=384, nodes=100)

    assert worker.wait_for_dependencies(SimpleNamespace(stats=stats)).nodes == 100
    assert max(attempts) == 15 and sum(attempts) > 150


def test_invalid_index_is_not_retried():
    with pytest.raises(RuntimeError, match="384"):
        worker.wait_for_dependencies(SimpleNamespace(stats=lambda: SimpleNamespace(dim=64)))


def test_delayed_postgres(monkeypatch):
    waits = []

    def connect(*args, **kwargs):
        if not waits:
            raise worker.psycopg.OperationalError()
        return "ready"

    monkeypatch.setenv("DATABASE_URL", "unused")
    monkeypatch.setattr(worker.time, "sleep", waits.append)
    monkeypatch.setattr(worker.psycopg, "connect", connect)
    assert worker.connect_database() == "ready" and waits == [10]


def test_restart_after_lost_acknowledgement(tmp_path, monkeypatch):
    path = tmp_path / "unix-00001.npz"
    np.savez(path, labels=np.arange(1, 131), vectors=np.ones((130, 384), dtype=np.float32))
    for site in ("devops", "unix"):
        (tmp_path / f"{site}.complete").touch()

    class PG:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params):
            return [(i,) for i in params[0] if i != 13]

    monkeypatch.setattr(worker, "connect_database", PG)
    stored = {}
    attempts = []

    def insert(rows):
        attempts.append(len(rows))
        for label, v in rows:
            assert stored.setdefault(label, v.tobytes()) == v.tobytes()
        if len(attempts) == 2:
            raise Unavailable

    client = SimpleNamespace(
        insert=insert,
        snapshot=lambda: len(stored),
        stats=lambda: SimpleNamespace(nodes=len(stored), dim=384, deleted=0),
    )
    db = sqlite3.connect(tmp_path / "progress.sqlite")
    with pytest.raises(Unavailable):
        worker.import_batches(client, db, tmp_path, "same-model")
    assert db.execute("SELECT count(*) FROM done").fetchone()[0] == 128
    db.close()
    db = sqlite3.connect(tmp_path / "progress.sqlite")
    worker.import_batches(client, db, tmp_path, "same-model")
    worker.import_batches(client, db, tmp_path, "same-model")
    assert len(stored) == 129 and 13 not in stored and attempts == [128, 1, 1]
    assert db.execute("SELECT count(*) FROM done").fetchone()[0] == 129
    with pytest.raises(RuntimeError, match="mismatch"):
        worker.import_batches(client, db, tmp_path, "different")
    stored.clear()
    with pytest.raises(RuntimeError, match="behind"):
        worker.import_batches(client, db, tmp_path, "same-model")
    db.close()
