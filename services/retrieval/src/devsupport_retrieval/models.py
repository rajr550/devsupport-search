"""Pinned, offline ONNX inference. Encoder CLS vectors and cross-encoder logits."""

import os
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ROOT = Path(os.environ.get("MODELS_DIR", "data/models"))
ort.disable_telemetry_events()


@lru_cache
def model(name):
    path = ROOT / name
    tok = Tokenizer.from_file(str(path / "tokenizer.json"))
    if name != "answer":
        tok.enable_truncation(max_length=512)
        tok.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = int(os.getenv("ORT_THREADS", "2"))
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return tok, ort.InferenceSession(
        str(path / "model.onnx"), options, providers=["CPUExecutionProvider"]
    )


def predict(name, inputs):
    tok, net = model(name)
    encoded = tok.encode_batch(inputs)
    feed = {
        key: np.array([getattr(row, attr) for row in encoded], dtype=np.int64)
        for key, attr in [
            ("input_ids", "ids"),
            ("attention_mask", "attention_mask"),
            ("token_type_ids", "type_ids"),
        ]
    }
    return net.run(None, feed)[0]


def embed(texts):
    vectors = predict("encoder", texts)[:, 0, :]
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)


def rerank(query, documents):
    return predict("reranker", [(query, doc) for doc in documents]).reshape(-1).tolist()
