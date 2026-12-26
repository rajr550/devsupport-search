"""Crash a disposable vector server over RPC with a deterministic seed."""

import argparse
import random
import subprocess
import time

import grpc

from devsupport_retrieval.vector import VectorClient, pb

SUPERVISOR = """
set -eu
while true; do
  vector_server /tmp/drill 2 0.0.0.0:50051 512 &
  pid=$!
  echo started
  if ! read -r command; then exit; fi
  kill -KILL "$pid"
  wait "$pid" 2>/dev/null || true
done
"""


def exercise(process, host, seed, rounds):
    rng = random.Random(seed)
    confirmed = 0
    for n in range(rounds + 1):
        assert process.stdout.readline().strip() == "started"
        client = VectorClient(host)
        grpc.channel_ready_future(client.channel).result(timeout=30)
        stats = client.stats()
        assert stats.last_applied_seqno == stats.nodes >= confirmed
        if stats.nodes:
            labels = client.search([1.0, 0.0], stats.nodes, stats.nodes)
            assert sorted(i for i, _ in labels) == list(range(1, stats.nodes + 1))
        if n == rounds:
            print("PASS seed", seed, "crashes", n, "recovered", stats.nodes, flush=True)
            return
        confirmed = client.insert(
            [(i, [1.0, float(i)]) for i in range(stats.nodes + 1, stats.nodes + 9)]
        )
        if n % 3 == 0:
            pending = client.stub.Snapshot.future(pb.SnapshotRequest(), timeout=10)
        else:
            pending = client.stub.Insert.future(
                pb.InsertRequest(
                    items=[
                        pb.Item(label=i, vector=[1.0, float(i)])
                        for i in range(confirmed + 1, confirmed + 25)
                    ]
                ),
                timeout=10,
            )
        time.sleep(rng.uniform(0, 0.002))
        process.stdin.write("kill\n")
        process.stdin.flush()
        try:
            response = pending.result()
            ack = response.applied_seqno if n % 3 else response.last_applied_seqno
            confirmed = max(confirmed, ack)
        except grpc.RpcError:
            pass
        client.channel.close()
        if (n + 1) % 10 == 0:
            print("restarts", n + 1, "acknowledged", confirmed, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--rounds", type=int, default=50)
    p.add_argument("--seed", type=int, default=931)
    args = p.parse_args()
    with subprocess.Popen(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "-p",
            "127.0.0.1:50058:50051",
            "--entrypoint",
            "/bin/sh",
            "devsupport-engine:local",
            "-c",
            SUPERVISOR,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            exercise(proc, "127.0.0.1:50058", args.seed, args.rounds)
        finally:
            proc.stdin.close()
