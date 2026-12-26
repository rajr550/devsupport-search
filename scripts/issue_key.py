"""Issue a revocable API token. Keep its plaintext file private."""

import argparse
import os
import secrets
from hashlib import sha256
from pathlib import Path

import psycopg

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument("--limit", type=int, default=120)
args = parser.parse_args()
token = secrets.token_urlsafe(32)
identifier = secrets.token_hex(12)
with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    conn.execute(
        "INSERT INTO api_keys(key_id,key_hash,name,rate_limit_per_min) VALUES(%s,%s,%s,%s)",
        (identifier, sha256(token.encode()).digest(), args.output.stem, args.limit),
    )
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
print("Issued", identifier, "to", args.output)
