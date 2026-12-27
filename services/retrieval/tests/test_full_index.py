"""Small independent ground truth for the streaming corpus audit."""

import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

source = Path(__file__).resolve().parents[3] / "scripts" / "check_full_index.py"
spec = importlib.util.spec_from_file_location("check_full_index", source)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


@pytest.fixture
def checkpoint():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE done(label INTEGER PRIMARY KEY,site TEXT)")
        db.executemany("INSERT INTO done VALUES (?,?)", [(i, "unix") for i in range(1, 21)])
        yield db


def test_reconcile(checkpoint):
    with closing(sqlite3.connect(":memory:")) as pg:
        pg.executescript("""
        CREATE TABLE posts(site TEXT, post_id INT, parent_id INT, deleted_at TEXT);
        CREATE TABLE chunks(label INT,site TEXT,post_id INT,status TEXT);
        INSERT INTO posts VALUES ('unix',1,NULL,NULL),('unix',2,NULL,'deleted'),('unix',3,2,NULL);
        INSERT INTO chunks VALUES (21,'unix',1,'tombstoned'),(22,'unix',3,'pending');
        """)
        pg.executemany(
            "INSERT INTO chunks VALUES (?,'unix',1,'pending')", [(i,) for i in range(20, 0, -1)]
        )
        connection = SimpleNamespace(cursor=lambda name: closing(pg.cursor()))
        assert audit.reconcile(connection, checkpoint) == {"unix": 20}
        checkpoint.execute("INSERT INTO done VALUES (21,'unix')")
        with pytest.raises(ValueError, match="additional"):
            audit.reconcile(connection, checkpoint)
        checkpoint.execute("UPDATE done SET site='devops' WHERE label=5")
        with pytest.raises(ValueError, match="label 5"):
            audit.reconcile(connection, checkpoint)
        checkpoint.execute("DELETE FROM done WHERE label=5")
        with pytest.raises(ValueError, match="label 5"):
            audit.reconcile(connection, checkpoint)


def test_exact_cross_batch_and_ties(tmp_path, checkpoint):
    rng = np.random.default_rng(52)
    vectors = rng.normal(size=(21, 4))
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    queries = vectors[[1, 3, 20]]
    labels = rng.permutation(21) + 1
    for i, batch in enumerate(np.array_split(labels, 3)):
        np.savez(tmp_path / f"unix-{i}.npz", labels=batch, vectors=vectors[batch - 1])
    result = audit.exact(tmp_path, checkpoint, queries, 20)
    assert result == [set(np.argsort(-scores)[:10] + 1) for scores in queries @ vectors[:20].T]
    for i, batch in enumerate(np.array_split(labels, 3)):
        np.savez(tmp_path / f"unix-{i}.npz", labels=batch, vectors=np.eye(4)[[0] * len(batch)])
    assert audit.exact(tmp_path, checkpoint, queries, 20) == [set(range(1, 11))] * 3
    np.savez(tmp_path / "unix-repeat.npz", labels=[10], vectors=np.eye(4)[:1])
    with pytest.raises(ValueError, match="Duplicate"):
        audit.exact(tmp_path, checkpoint, queries, 20)


def test_missing_or_invalid_embeddings(tmp_path, checkpoint):
    with pytest.raises(ValueError, match="0 of 20"):
        audit.exact(tmp_path, checkpoint, np.eye(3), 20)
    np.savez(tmp_path / "unix-bad.npz", labels=[1], vectors=np.zeros((1, 3)))
    with pytest.raises(ValueError, match="Non-unit"):
        audit.exact(tmp_path, checkpoint, np.eye(3), 20)
