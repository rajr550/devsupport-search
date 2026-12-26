# Local inference

The demo uses existing CPU hardware. Model downloads come from pinned public repositories, and inference runs locally. No remote provider token is read. The download script records and verifies SHA-256 digests for the three tokenizers and ONNX files.

| Stage | Repository | Revision | Output |
| --- | --- | --- | --- |
| Embedding | Xenova/bge-small-en-v1.5 | ea104dacec62c0de699686887e3f920caeb4f3e3 | 384 normalized float32 values |
| Rerank | Xenova/ms-marco-MiniLM-L-6-v2 | a09144355adeed5f58c8ed011d209bf8ee5a1fec | One logit per pair |
| Excerpt choice | onnx-community/Qwen2.5-0.5B-Instruct | 22942cb7d7ba4cc81bb4673549ca4d4614469b5e | A candidate number or abstention |

BGE matches the existing chunk tokenizer and engine dimension. The query and title plus chunk text each use at most 512 tokens. The embedding is the L2-normalized first-token representation. Every vector occupies 1,536 bytes before index overhead. The worker stages the exact float bytes in SQLite before RPC delivery to preserve a retry across a change of batch composition.

Hybrid uses reciprocal rank fusion with constant 60 and label tie breaks. Cached entries contain only candidate labels, scores and ranks. Postgres rechecks visibility and attribution for every response. A semantic answer cache is disabled because close wording can still change command meaning. Changing model or dimension requires a fresh vector volume, matching keyword directory, and a new cache namespace.

Ask screens out negative logit scores and missing licenses. The model sees short excerpts and selects at most one. Only a valid selection can return the original excerpt with a citation. Malformed selections, missing evidence and disabled AI yield abstention. The model cannot run commands. Verifying an excerpt’s provenance does not prove that it answers the question. Streaming emits words after selection and ends with the full JSON response.
