# Retrieval and answer selection

The encoder and reranker run on the host that serves search. The download script records and verifies SHA-256 digests for both tokenizers and ONNX files. [Optional Groq generation](groq.md) runs separately.

| Stage | Repository | Revision | Output |
| --- | --- | --- | --- |
| Embedding | Xenova/bge-small-en-v1.5 | ea104dacec62c0de699686887e3f920caeb4f3e3 | 384 normalized float32 values |
| Rerank | Xenova/ms-marco-MiniLM-L-6-v2 | a09144355adeed5f58c8ed011d209bf8ee5a1fec | One logit per pair |

BGE matches the existing chunk tokenizer and engine dimension. The query and title plus chunk text each use at most 512 tokens. The embedding is the L2-normalized first-token representation. Every vector occupies 1,536 bytes before index overhead. The worker stages the exact float bytes in SQLite before RPC delivery to preserve a retry across a change of batch composition.

Hybrid uses reciprocal rank fusion with constant 60 and label tie breaks. Cached retrieval entries contain only candidate labels, scores and ranks. Postgres rechecks visibility and attribution for every response. A semantic answer cache is disabled because close wording can still change command meaning. Changing model or dimension requires a fresh vector volume, matching keyword directory, and a new cache namespace.

Ask considers licensed answer posts and screens out negative retrieval logits. MiniLM scores the actual passage separately from the title. A minimum logit of 3, shell checks and filtered-subset checks are heuristics. The best matching excerpt is the fallback. When configured, Groq can synthesize a response from up to three qualifying passages. The API checks source numbers, verbatim quotes and code before returning generated text. These checks do not establish factual accuracy. Streaming emits words after validation and ends with the full JSON response.
