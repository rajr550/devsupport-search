import sqlite3
from types import SimpleNamespace

import numpy as np
import tantivy

from devsupport_retrieval import indexer


def test_remove_unsigned_label():
    idx = tantivy.Index(indexer.build_schema())
    writer = idx.writer(num_threads=1)
    for label in (101, 102):
        doc = tantivy.Document()
        doc.add_unsigned("label", label)
        writer.add_document(doc)
    writer.commit()
    indexer.remove_label(idx, writer, 101)
    writer.commit()
    idx.reload()
    assert idx.searcher().num_docs == 1
    assert idx.searcher().search(idx.parse_query("label:102", ["label"])).count == 1


def test_retry_after_lost_ack(tmp_path, monkeypatch):
    file = tmp_path / "progress.sqlite"
    db = sqlite3.connect(file)
    db.execute("CREATE TABLE staged(label INTEGER PRIMARY KEY,vector BLOB)")
    items = [SimpleNamespace(label=i, title="test", body="body") for i in range(2)]
    monkeypatch.setattr(indexer, "embed", lambda _: np.array([[0.1, 0.2], [0.3, 0.4]]))
    batch = indexer.staged_vectors(items, db)
    db.close()
    db = sqlite3.connect(file)
    monkeypatch.setattr(indexer, "embed", lambda _: np.zeros((1, 2)))
    retry = indexer.staged_vectors([items[1]], db)
    assert retry[0][1].tobytes() == batch[1][1].tobytes()
    db.close()
