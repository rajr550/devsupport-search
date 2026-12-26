"""Client for the internal-only C++ service. Generated types use the checked-in schema."""

import os
import sys
from pathlib import Path

import grpc

sys.path.append(str(Path(__file__).resolve().parents[4] / "engine" / "proto"))
pb, rpc = grpc.protos_and_services("vector_index.proto")


class VectorClient:
    def __init__(self, endpoint=None):
        self.channel = grpc.insecure_channel(
            endpoint or os.getenv("VECTOR_HOST", "127.0.0.1:50051")
        )
        self.stub = rpc.VectorIndexStub(self.channel)

    def stats(self):
        return self.stub.Stats(pb.StatsRequest(), timeout=2)

    def insert(self, rows):
        return self.stub.Insert(
            pb.InsertRequest(items=[pb.Item(label=i, vector=v) for i, v in rows]), timeout=60
        ).applied_seqno

    def delete(self, labels):
        return self.stub.Delete(pb.DeleteRequest(labels=labels), timeout=30).applied_seqno

    def search(self, query, k=100, ef=64):
        r = self.stub.Search(pb.SearchRequest(vector=query, k=k, ef_search=ef), timeout=2)
        return [(h.label, h.score) for h in r.hits]

    def snapshot(self):
        return self.stub.Snapshot(pb.SnapshotRequest(), timeout=300).last_applied_seqno

    def compact(self):
        return self.stub.Compact(pb.CompactRequest(), timeout=3600).last_applied_seqno
