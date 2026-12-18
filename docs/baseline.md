# DevSupport Search: Week 2 BM25 Baseline Report

- **Date:** 2026-12-18
- **Evaluation & index commit:** `669cc5f` (CQADupStack sanity check logged at `c7fe09d`)
- **Retrieval engine:** Tantivy (`tantivy==0.27.0`), chunk-level indexing collapsed to parent question score (`max` over question and answer chunks)
- **Confidence intervals:** 1,000-resample bootstrap 95% intervals (`2.5th`–`97.5th` percentiles, `seed=0`) over queries

---

## 1. Corpus & Time-Split Evaluation Set (`unix.stackexchange.com`)

### Ingestion & Corpus Counts

| Stage / Artifact | Count / Size |
| --- | ---: |
| `Posts.xml` seen / parsed (`devops`, smoke test) | 13,564 seen / 12,997 parsed |
| `Posts.xml` seen / parsed (`unix`) | 593,538 seen / 589,574 parsed (238,249 Q, 351,325 A) |
| `PostLinks.xml` (`unix`) | 66,683 total (56,376 linked, 10,307 duplicate `LinkTypeId=3`) |
| Replayed Kafka events (`posts.raw`, `unix`) | 891,242 (589,574 `post.created` + 301,668 `post.edited`, `0` DLQ) |
| Postgres active / tombstoned chunks (`devops` + `unix`) | 1,019,961 `pending` / 599,122 `tombstoned` |
| Active pre-cutoff `unix` chunks indexed | **891,326** |
| Tantivy pre-cutoff index size (`default` tokenizer) | **249,126,675 bytes** (237.6 MiB) |
| Tantivy pre-cutoff index size (`en_stem` tokenizer) | **243,939,998 bytes** (232.6 MiB) |

### Time Split & Leakage Verification ([meta.json](../eval/data/unix/meta.json))

- **Cutoff `T` (~10% newest questions holdout):** `2022-06-14T23:55:14.253000+00:00`
- **Pre-`T` questions:** `214,424` (`90.00%`) | **Post-`T` questions:** `23,825` (`10.00%`)
- **Duplicate links (`LinkTypeId=3`, active Q pairs):** `10,101` total (`9,811` / `97.1%` point older `target.created_at < query.created_at`; `290` newer/equal)
- **Queries (`post_T` questions with `pre_T` indexed target):** `601` total (**`321` `dev`**, **`280` `test`** via deterministic `sha256(str(post_id))[0] % 2`)
- **Unique relevant target questions:** `554`
- **Leakage check against `data/tantivy/unix_default`:** `0 / 601` query `post_id`s present in the index; `0 / 554` target questions missing from the pre-`T` index.

---

## 2. CQADupStack (`unix` subforum) Sanity Check

Evaluated BEIR `mteb/cqadupstack-unix` (`47,382` corpus documents, `1,072` test queries, `1,694` qrel rows) using [bm25.py](../services/retrieval/src/devsupport_retrieval/bm25.py) and [cqadupstack.py](../eval/src/devsupport_eval/cqadupstack.py) to verify the indexing, query-escaping, and metric harness against published references:

| Configuration | Recall@10 [95% CI] | MRR@10 [95% CI] | nDCG@10 [95% CI] | Runtime |
| --- | --- | --- | --- | ---: |
| Published Anserini Reference (`multifield`, equal weights) | — | — | `0.2788` | — |
| Published BEIR Paper BM25 (12-subforum mean) | — | — | `0.2990` | — |
| Tantivy `default`, multifield (`title=1.0, body=1.0`) | `0.3466` `[0.3200, 0.3722]` | `0.2706` `[0.2455, 0.2949]` | **`0.2760`** `[0.2530, 0.2996]` | 14.76s |
| Tantivy `en_stem`, multifield (`title=1.0, body=1.0`) | `0.3672` `[0.3391, 0.3936]` | `0.2820` `[0.2582, 0.3052]` | **`0.2894`** `[0.2660, 0.3124]` | 11.98s |
| Tantivy `default`, flat (`title + text` in `body`) | `0.3409` | `0.2859` | **`0.2837`** `[0.2597, 0.3068]` | — |
| Tantivy `en_stem`, flat (`title + text` in `body`) | `0.3619` | `0.2938` | **`0.2936`** `[0.2701, 0.3172]` | — |

The multifield (`1:1`) `default` and `en_stem` scores (`0.2760` and `0.2894`) straddle Anserini's `0.2788` reference on `cqadupstack-unix`, confirming there is no bug in query escaping, qrels parsing, or metric calculation. Note that boosting `title` 2x (`title=2.0, body=1.0`) lowers CQADupStack nDCG@10 (`0.2515` `default` / `0.2631` `en_stem`) because BEIR `title` fields are shorter and repeated body terms match better with equal field weighting.

---

## 3. `unix` BM25 Baseline & Frozen Test Results

All `test` runs (`280` queries) were executed **once** after freezing hyperparameters exclusively on `dev` (`321` queries).

### `dev` Split (`321` queries, `891,326` chunks)

| Setting | Recall@10 [95% CI] | MRR@10 [95% CI] | nDCG@10 [95% CI] | Runtime |
| --- | --- | --- | --- | ---: |
| Pre-tag-fix baseline, Variant A (`title` only, `default`) | `0.1262` `[0.0903, 0.1620]` | `0.0683` `[0.0443, 0.0930]` | `0.0782` `[0.0543, 0.1034]` | 18.21s |
| Pre-tag-fix baseline, Variant B (`title + body`, `default`) | `0.1542` `[0.1153, 0.1931]` | `0.0784` `[0.0550, 0.1041]` | `0.0956` `[0.0702, 0.1228]` | 155.10s |
| Baseline Variant A (`title` only, `default`, `2.0/1.0/1.0`) | `0.1417` `[0.1059, 0.1807]` | `0.0789` `[0.0543, 0.1051]` | `0.0905` `[0.0649, 0.1175]` | 48.67s |
| Baseline Variant B (`title + body`, `default`, `2.0/1.0/1.0`) | `0.1791` `[0.1386, 0.2212]` | `0.0861` `[0.0620, 0.1108]` | `0.1068` `[0.0812, 0.1340]` | 186.53s |
| **Frozen Tuned (`variant c`, `max_body_words=120`, `default`, `2.0/1.0/0.5`)** | **`0.1848`** `[0.1448, 0.2279]` | **`0.0961`** `[0.0698, 0.1241]` | **`0.1157`** `[0.0882, 0.1448]` | 132.38s |

### Frozen `test` Split (`280` unseen queries, `891,326` chunks — single run)

| Setting | Recall@10 [95% CI] | MRR@10 [95% CI] | nDCG@10 [95% CI] | Runtime |
| --- | --- | --- | --- | ---: |
| Baseline Variant A (`title` only, `default`, `2.0/1.0/1.0`) | `0.1152` `[0.0804, 0.1545]` | `0.0699` `[0.0452, 0.0991]` | `0.0787` `[0.0529, 0.1088]` | 33.27s |
| Baseline Variant B (`title + body`, `default`, `2.0/1.0/1.0`) | `0.1411` `[0.1017, 0.1804]` | `0.0799` `[0.0531, 0.1092]` | `0.0916` `[0.0641, 0.1215]` | 160.38s |
| **Frozen Tuned (`variant c`, `max_body_words=120`, `default`, `2.0/1.0/0.5`)** | **`0.1536`** `[0.1125, 0.1982]` | **`0.0824`** `[0.0556, 0.1130]` | **`0.0969`** `[0.0696, 0.1297]` | 119.68s |

On the held-out `test` split, the frozen configuration improves over title-only Variant A by **`+33.3%` Recall@10**, **`+17.9%` MRR@10**, and **`+23.1%` nDCG@10**, and beats noisy full-body Variant B (`0.0969` vs `0.0916` nDCG@10) in `25%` less query time.

---

## 4. `dev` Error Analysis (30 Sampled Failures) & Tuning Decisions

### Pipeline Bug Uncovered During Failure Inspection

Inspecting failures revealed `tags=[]` on all `238,249` `unix` questions: Stack Exchange's March 2024 dump format stores tags pipe-delimited (`Tags="|linux|bash|"`) rather than legacy angle brackets (`<linux><bash>`). Fixing [`parse_tags`](../services/workers/src/devsupport_workers/dump_parser.py) and backfilling `posts.tags` immediately raised `dev` baseline nDCG@10 (`0.0782 -> 0.0905` for Variant A; `0.0956 -> 0.1068` for Variant B).

### 30-Failure Cause Breakdown (`unix` `dev` Variant A, `seed=42`, `276 / 321` misses or rank > 10)

| Failure Cause | Count | Examples & Observations |
| --- | ---: | --- |
| **Vocabulary mismatch** | **22** | Symptom vs canonical phrasing (`"occupying hard disk space"` vs `"measure disk usage"` `723040->120311`; `"monitor model"` vs `"manufacturer and product ID... display"` `745495->506449`; `"Debian 8"` vs `"jessie"` `759695->508724`; `"suffix"` vs `"extension"` `769654->556545`). Often key tools (`du`/`df`, `dd`, `megaraid`) appear only in the question body. |
| **Code-heavy query** | **3** | Core question lives in shell/syntax tokens stripped or flattened (`SEED=${4-20}` vs `${1- hour}` `711843`; `""` vs `''` vs `$''` quoting `762767`; `systemd.service` script + `status=203/EXEC` `730321`). |
| **Very short query** | **2** | Under-specified titles like `"tail -f, multi sed"` (`762184`) and `"Confused about java -version"` (`735796`), where high title boost caused `"Confused about"` to match unrelated questions. |
| **Label noise** | **2** | Broad or tangential duplicate closures (`725024` structured CSV grep linked to `366` non-matching grep output; `736355` disk read speed linked alongside `27249` general disk copy). |
| **Target has little text** | **1** | Target `506449` has only 244 HTML characters (~35 prose words). |
| **Total** | **30** | |

### Summary of Selected `dev` Tuning Experiments (`321` queries)

Note: `tantivy==0.27.0` fixes BM25 constants internally (`k1`, `b` are not exposed on `Index`/`Searcher`), so tuning explored tokenizers, field subsets/boosts, and query construction:

| Experiment (`dev`) | nDCG@10 | Recall@10 | MRR@10 | Takeaways |
| --- | ---: | ---: | ---: | --- |
| `default`, `va`, `title=2.0, body=1.0, tags=1.0` | `0.0905` | `0.1417` | `0.0789` | Misses body tools/details (`dd`, `megaraid`, `du`/`df`). |
| `en_stem`, `va`, `title=1.0, body=1.0, tags=1.0` | `0.0998` | `0.1412` | `0.0899` | Stemming helps short title-only queries (`+0.0093`). |
| `en_stem`, `va`, `title + body` only (no `tags` field) | `0.0843` | `0.1324` | `0.0737` | Dropping `tags` index field hurts (`-0.0136`). |
| `default`, `vb` (full body), `2.0/1.0/1.0` | `0.1068` | `0.1791` | `0.0861` | Full logs/code add noise and slow search (`186.5s`). |
| `en_stem`, `vb` (full body), `1.5/1.0/0.5` | `0.1070` | `0.1729` | `0.0885` | Lowering tag noise helps `en_stem` `+0.0103` vs `2/1/1`. |
| `en_stem`, `vc` (`max_body_words=120`), `2.0/1.0/1.0` | `0.1102` | `0.1750` | `0.0917` | Truncating long bodies beats full body (`+0.0135`). |
| `default`, `vc` (`max_body_words=120`, keep code tokens), `1.5/1.0/0.5` | `0.1096` | `0.1713` | `0.0923` | Keeping raw code blocks dilutes BM25 scores (`1.5/1.0/0.5` prose-only: `0.1120`). |
| **`default`, `vc` (`max_body_words=120`), `2.0/1.0/0.5` (Frozen)** | **`0.1157`** | **`0.1848`** | **`0.0961`** | Preserves exact technical tokens (`default`), keeps leading prose without log/code noise (`vc120`), downweights generic tags (`0.5`). |

---

## 5. Reproduction Commands

With the Postgres stack running (`POSTGRES_PORT=5433`) and `unix` ingested (`589,574` posts, `66,683` links):

```powershell
# 1. Build deterministic time-split evaluation files
python eval/build_eval.py --site unix --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport

# 2. Build pre-cutoff Tantivy index (stage in %TEMP% on Windows to avoid OneDrive lock contention)
python -m devsupport_retrieval.bm25 build `
  --site unix --index-dir "$env:TEMP\unix_default_tmp" `
  --cutoff 2022-06-14T23:55:14.253000+00:00 --tokenizer default `
  --commit-every 1000000 --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
Copy-Item -Recurse "$env:TEMP\unix_default_tmp" data\tantivy\unix_default

# 3. Evaluate frozen tuned config on test split
python eval/run_eval.py `
  --index-dir data/tantivy/unix_default `
  --queries eval/data/unix/queries.jsonl --qrels eval/data/unix/qrels.jsonl `
  --out eval/results/unix_test_tuned_vc120.json `
  --split test --variant c --max-body-words 120 `
  --tokenizer default --title-boost 2.0 --body-boost 1.0 --tags-boost 0.5 `
  --site unix --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport

# 4. Run CQADupStack (unix) sanity check
python eval/run_cqadupstack.py --tokenizer default --title-boost 1.0 --body-boost 1.0 --out eval/results/cqadupstack_unix_default_1_1.json
python eval/run_cqadupstack.py --tokenizer en_stem --title-boost 1.0 --body-boost 1.0 --out eval/results/cqadupstack_unix_en_stem_1_1.json
```
