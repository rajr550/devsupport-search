"""Encrypted local pg_dump and restore drill. Requires Docker and cryptography."""

import argparse
import os
import secrets
import subprocess as sp
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BLOCK = 1024 * 1024
IMAGE = "postgres:16-alpine"
DUMP = [
    "docker",
    "exec",
    "devsupport-postgres-1",
    "pg_dump",
    "-U",
    "devsupport",
    "-Fc",
    "-Z1",
    "devsupport",
]
COUNTS = (
    "SELECT (SELECT count(*) FROM posts), (SELECT count(*) FROM chunks), "
    "(SELECT count(*) FROM post_links)"
)


def backup(path, key):
    nonce = secrets.token_bytes(12)
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    with path.open("xb") as target, sp.Popen(DUMP, stdout=sp.PIPE) as process:
        target.write(nonce)
        while block := process.stdout.read(BLOCK):
            target.write(enc.update(block))
        if process.wait():
            raise RuntimeError("pg_dump failed, discard incomplete archive")
        target.write(enc.finalize())
        target.write(enc.tag)
    print("Encrypted", path, path.stat().st_size, "bytes", flush=True)


def read_dump(path, key):
    with path.open("rb") as src:
        size = src.seek(-16, 2)
        tag = src.read(16)
        src.seek(0)
        dec = Cipher(algorithms.AES(key), modes.GCM(src.read(12), tag)).decryptor()
        while src.tell() < size:
            yield dec.update(src.read(min(BLOCK, size - src.tell())))
        yield dec.finalize()


def drill(path, key):
    for _ in read_dump(path, key):
        pass  # Authenticate the entire archive before starting PostgreSQL.
    cid = sp.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--network",
            "none",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=trust",
            IMAGE,
        ],
        text=True,
    ).strip()
    cmd = ["docker", "exec", "-i", cid]
    try:
        for _ in range(60):
            if not sp.call(
                cmd + ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"], stdout=sp.DEVNULL
            ):
                break
            time.sleep(1)
        else:
            raise TimeoutError("Isolated database did not start")
        with sp.Popen(
            cmd
            + [
                "pg_restore",
                "-U",
                "postgres",
                "--exit-on-error",
                "--no-owner",
                "--no-acl",
                "-d",
                "postgres",
            ],
            stdin=sp.PIPE,
        ) as proc:
            for chunk in read_dump(path, key):
                proc.stdin.write(chunk)
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError("Restore failed")
        counts = sp.check_output(cmd + ["psql", "-U", "postgres", "-Atc", COUNTS], text=True)
        print("Restored posts | chunks | links", counts.strip())
    finally:
        sp.run(["docker", "stop", cid], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["backup", "drill"])
    p.add_argument("archive", type=Path)
    p.add_argument("key", type=Path)
    args = p.parse_args()
    if args.action == "backup" and not args.key.exists():
        fd = os.open(
            args.key,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_BINARY
            if os.name == "nt"
            else os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
    start = time.monotonic()
    (drill if args.action == "drill" else backup)(args.archive, args.key.read_bytes())
    print("Seconds", round(time.monotonic() - start, 1))
