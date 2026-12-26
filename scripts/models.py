"""Fetch pinned local-only inference assets. No remote model code is executed."""

import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

MODELS = {
    "encoder": (
        "Xenova/bge-small-en-v1.5",
        "ea104dacec62c0de699686887e3f920caeb4f3e3",
        "model_quantized",
    ),
    "reranker": (
        "Xenova/ms-marco-MiniLM-L-6-v2",
        "a09144355adeed5f58c8ed011d209bf8ee5a1fec",
        "model_quantized",
    ),
    "answer": (
        "onnx-community/Qwen2.5-0.5B-Instruct",
        "22942cb7d7ba4cc81bb4673549ca4d4614469b5e",
        "model_q4",
    ),
}


WORDPIECE = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"
EXPECTED = {
    "encoder": {
        "tokenizer.json": WORDPIECE,
        "model.onnx": "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
    },
    "reranker": {
        "tokenizer.json": WORDPIECE,
        "model.onnx": "e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe",
    },
    "answer": {
        "tokenizer.json": "a8506e7111b80c6d8635951a02eab0f4e1a8e4e5772da83846579e97b16f61bf",
        "model.onnx": "09235a3b1c135cd04ef570e5053b5c079e028078a2cc5f76ba6a251e91bf3296",
    },
}


def fetch(name):
    repo, revision, model = MODELS[name]
    dst = Path("data/models") / name
    dst.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for src, out in [
        ("tokenizer.json", "tokenizer.json"),
        ("onnx/" + model + ".onnx", "model.onnx"),
    ]:
        path = dst / out
        if not path.exists():
            tmp = path.with_suffix(".partial")
            with (
                urllib.request.urlopen(
                    f"https://huggingface.co/{repo}/resolve/{revision}/{src}", timeout=180
                ) as r,
                tmp.open("wb") as f,
            ):
                shutil.copyfileobj(r, f)
            tmp.replace(path)
        with path.open("rb") as f:
            hashes[out] = hashlib.file_digest(f, "sha256").hexdigest()
    if hashes != EXPECTED[name]:
        raise ValueError(f"Unexpected weights or tokenizer for {name}")
    (dst / "manifest.json").write_text(
        json.dumps(dict(repo=repo, revision=revision, sha256=hashes))
    )
    print(name, hashes, flush=True)


if __name__ == "__main__":
    for name in sys.argv[1:] or MODELS:
        fetch(name)
