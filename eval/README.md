# Retrieval evaluation

`evaluate_evidence.py` measures retrieval quality against a golden set (`golden_set.jsonl`). It is read-only: it works
on a temporary copy of the database and verifies (SHA-256) that the original is unchanged. Gemini is not called.
The embedding and reranker models must already be in the local HuggingFace cache, because the script runs offline.
Model names, collection, `retrieval_k`, score threshold and reranker settings are read from `core/settings.py`, the
same as the app; shared code is in `common.py`.

A result counts as a hit only if it is the expected file and page **and** contains the expected answer text
(evidence phrases in `tests/test_golden_set.py`). Page-level hits are reported separately for information.

All metrics come from an exact ranking (every stored vector compared with the question), so a run gives the same
numbers every time. The app's approximate search is measured next to it; see "Exact ranking and HNSW recall".

```bash
# Vector search only (the app with RERANKER_ENABLED=false)
python eval/evaluate_evidence.py --k 10 --out eval/results/<name>.json

# Same flow as the app: top candidates -> score threshold -> reranker -> top retrieval_k
python eval/evaluate_evidence.py --rerank-model cross-encoder/mmarco-mMiniLMv2-L12-H384-v1 --k 10 --out eval/results/<name>.json
```

| Option | Default | |
|---|---|---|
| `--chroma-dir` | `CHROMA_DIR` from settings | Database to measure |
| `--golden` | `eval/golden_set.jsonl` | Question file |
| `--k` | `5` | Reported depth (at least 3 and `retrieval_k`) |
| `--rerank-model` | none | Cross-encoder model; omit for vector ranking |
| `--candidate-k` | `rerank_candidate_k` from settings (`10`) | Candidates passed to the reranker; `--k` must not exceed it |
| `--recall-depth` | the app's candidate depth | Depth for HNSW recall (see below); does not change the metrics |
| `--overwrite` | off | Replace an existing `--out` file |

"Reaches Gemini" follows the app: without the reranker, the top `retrieval_k` chunks that pass the threshold; with the
reranker, the threshold is applied to the candidates first, then the reranker order, then the top `retrieval_k`.
The flow is defined once (`production_llm_chunks` in `evaluate_evidence.py`) and used by both scripts.
With a reranker the report also contains per-question rerank scores and the rerank time (mean, p95, max).

## Exact ranking and HNSW recall

The app searches Chroma's HNSW index, which is approximate and is rebuilt in memory every time the database is opened.
Some openings miss a chunk that is really among the nearest ones (`notes.md` item 41). If the evaluation used that
search, numbers could change between runs and a change (e.g. chunking) could not be told apart from index luck.

So both scripts (`evaluate_evidence.py` and `evaluate_negative.py`):

1. Load every chunk with its vector once (`common.load_vectors`; stops if counts, vectors or metadata are inconsistent).
2. Rank all chunks by exact distance for each question (`common.exact_ranking`). Distance and score are the same as
   Chroma's `l2` and LangChain's `1 - d/√2`, so scores are on the app's scale and the thresholds stay valid.
   **All metrics, candidates and threshold sweeps come from this ranking.**
3. Run the app's HNSW search with the same question vector, at the depth the app uses (`--candidate-k` with the
   reranker, `retrieval_k` without; `--recall-depth` can ask for more).
4. Check that each chunk HNSW returns has the same distance as in the exact ranking (`common.check_distance_agreement`,
   tolerance 1e-4; measured difference about 1e-7). A mismatch stops the run: it would mean a different distance metric.
5. Report what HNSW missed (`common.recall_at_k`), without changing the metrics:
   - per question: `hnsw_recall` (`k`, `found`, `recall`, missed chunks with their exact rank), and whether the result
     would differ with HNSW (`evidence_reaches_llm_hnsw`; in `evaluate_negative.py` `sends_to_gemini_hnsw` and
     `hnsw_changes_outcome`, the miss that matters for unanswerable questions);
   - in the summary: mean recall, questions with a miss, missed evidence; the console lists each miss as `UYARI`.

A run never stops because HNSW missed something. The meta block records `ranking: "exact"`, both depths and the largest
distance difference.

Databases are built with `scripts/build_db.py` (into a new directory; `--chroma-dir` then measures it). It rebuilds
`chroma_db_normalization` exactly (checked on 2026-11-07: same ids, texts and metadata, same results). That database
was originally built by `eval/build_normalization_db.py` (blank-line normalization experiment), removed since.

## Question sets

- `golden_set.jsonl`: 80 answerable questions: `meb_yonetmelik.pdf` 31 (q01–q25, q75–q80),
  `AcilSaglikHizmetleri.pdf` 16 (q26–q35, q57–q62), `isg.pdf` 16 (q36–q45, q63–q68), `KanMerkezleriYonetmelik.pdf` 17
  (q46–q56, q69–q74). q57–q80 were added on 2026-11-10 as harder questions: paraphrased, with a distractor on the same
  page, or with the answer inside a long list (see each record's `note`).
- `negative_set.jsonl`: 55 questions the documents cannot answer, for calibrating the score threshold: 44 near-domain
  (close to a document's topic, often with a misleading phrase; 11–12 per document; n41–n56 added on 2026-11-10) and 11
  out-of-domain. n19 was removed: `isg.pdf` p.10 says the fee is "Bakanlıkça belirlenen belge veya vize bedeli", a
  partial answer; its id is not reused.
  They are checked by `tests/test_negative_set.py`.

The results below were measured on the first 56 answerable and 39 unanswerable questions, before q57–q80 and n41–n56
were added. The new questions are meant to be measured first with the current thresholds unchanged, so they show
whether the thresholds hold on questions they were not chosen on.

## Score thresholds

```bash
python eval/evaluate_negative.py --out eval/results/<name>.json
```

Runs the golden and negative questions through the app's retrieval (top 10 of the exact ranking, reranker scores) and
records the best e5 score and the best reranker score per question. It prints how many unanswerable questions would reach Gemini
and how many answerable questions would be rejected for a range of thresholds; it does not choose a threshold.

| Best score per question | Answerable (lowest) | Near-domain unanswerable (highest) |
|---|---|---|
| e5 | 0.768 | 0.804 |
| Reranker | −1.78 (q16) | −1.24 (n03) |

The e5 scores overlap widely, the reranker scores only slightly. The app therefore keeps e5 ≥ 0.72 as a coarse filter
(it blocks all 11 out-of-domain questions and no answerable one) and adds `rerank_score_threshold = -2.0`:

| Reaches Gemini | e5 ≥ 0.72 only | + reranker ≥ −2.0 (app default) |
|---|---|---|
| Near-domain unanswerable | 28/28 | 4/28 (n03, n24, n29, n30) |
| Out-of-domain unanswerable | 0/11 | 0/11 |
| Answerable | 56/56 | 56/56 |

Result files (`eval/old-results/`): `negative_mminilm_c10_gate_39neg_exact.json` (app flow, current set, exact ranking, 2026-11-06; the
reference). `negative_mminilm_c10_gate_39neg.json` is the same run made earlier with HNSW: in that run HNSW missed a
candidate for n08, n09 and n10. Only n10 matters: its best reranker score is −3.36, not −7.64, so the highest
out-of-domain reranker score is −3.36 (not −3.49) and the reranker sweep at −5.0 to −3.5 lets one more out-of-domain
question through. The flow above (4/28, 0/11, 56/56) and the −2.0 threshold are unaffected. `negative_mminilm_c10.json`
(before the reranker threshold) and `negative_mminilm_c10_gate.json` still include n19 (40 questions); the threshold was
chosen on those runs. For the questions that do reach Gemini, the prompt asks it to reply `BILGI_YOK` when the chunks contain
nothing relevant; the app then returns the same `no_result` response (checked by hand for n29).
The margin is small (q16 at −1.78), and the thresholds were chosen on the questions they are reported on, so new
questions should be added before tightening them. Reranker scores are raw model outputs; re-measure if the model changes.

## Current results

Results up to 2026-12-06 are in `eval/old-results/`, 2026-12-07 – 2026-12-12 (R1, R2) in `eval/old-results-2/`; new runs go to `eval/results/`.

### Baseline: app database with 10 PDFs (2026-12-07)

The app database (`chroma_db_normalization`, 1,042 chunks) as it is used now: `KanMerkezleriYonetmelik.pdf` was
re-uploaded with pypdf 7.2.0 (2026-12-06) and `kilik_kiyafet_yonetmelik.pdf` was added (10 chunks). Same settings
as before (e5 threshold 0.72, mMiniLM, 10 candidates, reranker threshold −2.0, exact ranking).

| | Before the re-upload (pypdf6, 9 PDFs) | Baseline (10 PDFs) |
|---|---|---|
| Hit@1 / Hit@3 / Hit@10 | 71 / 79 / 79 | 69 / 77 / 77 |
| MRR | 0.933 | 0.908 |
| Evidence reaching Gemini | 79/80 | 77/80 |
| Near-domain negatives reaching Gemini | 10/44 | 10/44 |
| Out-of-domain reaching Gemini | 0/11 | 0/11 |
| Rerank time per question (CPU, mean) | 2.3 s | 3.1 s (machine load varies between runs) |

The only losses are q54 and q74 (`KanMerkezleriYonetmelik.pdf`, chunk boundaries after the re-upload; see below).
The new PDF changed no answerable result and no negative outcome. Result files:
`evidence_2026-12-07_base_10pdf.json`, `negative_2026-12-07_base_10pdf.json`.

**sentence-transformers 5.6.0 → 6.3.0 (2026-12-07):** e5 embeddings and reranker scores are bit-identical (largest
difference 0.0 on 20 questions × 3 passages), and every per-question result of both scripts matches the baseline
(77/80, 10/44, 0/11; rerank mean 2.95 s). Result files: `evidence_2026-12-07_st6.json`, `negative_2026-12-07_st6.json`.

### Reranker speed (R2, `scripts/bench_reranker.py`)

The e5 candidates of all 135 questions are collected once (`rerank_candidates_2026-12-07.json`); each option is timed
on the same input, one question at a time, on **1 thread** (Docker runs the app with `OMP_NUM_THREADS=1`), and its
scores and outcome are compared with the baseline (median of 3 timings per question; Windows, outside Docker).

| | PyTorch (baseline) | ONNX fp32 | ONNX int8 |
|---|---|---|---|
| Time per question (1 thread) | 4.38 s mean (p95 5.4 s) | about 8 % slower | about 9 % faster |
| Score difference (mean / max) | — | 0.000002 / 0.000013 | 0.95 / 5.0 |
| Evidence reaching Gemini | 77/80 | 77/80 | 77/80 |
| Near-domain negatives reaching Gemini | 10/44 | 10/44 | 7/44 |
| Out-of-domain reaching Gemini | 0/11 | 0/11 | 0/11 |
| Questions whose 3 chunks for Gemini change | — | 0 | 31/80 answerable |

With 4 threads the baseline takes 2.64 s. Question+chunk pairs are 267 tokens (median), at most 349, so a 384-token
limit changes nothing; a 256-token limit cuts 66 % of the pairs and the evidence of q32 and q42. The ONNX models are
exported with `torch.onnx.export` and run with onnxruntime (`scripts/onnx_reranker.py`), because `optimum-onnx`
requires transformers < 4.58. fp32 ONNX is not used. int8 keeps the outcome (same at thresholds −2.0 to −1.75) but
moves the scores a lot; for 0.4 s per question it is postponed. Result files: `rerank_bench_baseline.json`,
`rerank_bench_onnx_fp32.json`, `rerank_bench_onnx_int8.json`.

### 80 answerable + 55 unanswerable questions (2026-12-06)

`chroma_db_normalization` (1031 chunks, 9 PDFs), app flow (reranker, 10 candidates, `k=10`), exact ranking. The same
measurement on a database rebuilt with pypdf 7.2.0 (`chroma_db_pypdf7`, 1029 chunks) is shown next to it:

| Metric | pypdf 6.21.4 (app database) | pypdf 7.2.0 (rebuilt) |
|---|---|---|
| Evidence Hit@1 / Hit@3 / Hit@10 | 71 / 79 / 79 | 69 / 77 / 77 |
| Evidence MRR | 0.933 | 0.908 |
| Correct chunk reaches Gemini | 79/80 | 77/80 |
| Near-domain unanswerable reaching Gemini | 10/44 | 10/44 |
| Out-of-domain unanswerable reaching Gemini | 0/11 | 0/11 |
| Lowest answerable reranker score (q16) | −1.78 | −1.78 |
| Rerank time per question, mean / p95 | 2.29 / 3.03 s | 2.51 / 3.31 s |

Missed with 6.21.4: q23 (never reaches Gemini). With 7.2.0 q21, q54 and q74 are lost and q78 is gained. pypdf 7.2.0
removes 1,928 spaces (1,237 inside words, e.g. `Eğ itim` → `Eğitim`) and changes no other character
(`scripts/compare_pdf_extraction.py`). The losses come from shifted chunk boundaries, not from the text: the shorter
text moves the 1200-character windows, and e.g. q54's evidence sentence moves from the start of its chunk to the middle
of a chunk that begins with another paragraph. The evidence still sits whole inside one chunk in both databases.
The app database was therefore kept. Chunking by article (`madde`) is not retried: it lost to `page` in
experiment A (`experiment_A_results/`).

Result files (`eval/old-results/`): `evidence_2026-12-06_pypdf6_80q.json`, `negative_2026-12-06_pypdf6_80q55n.json`,
`evidence_2026-12-06_pypdf7_80q.json`, `negative_2026-12-06_pypdf7_80q55n.json`, `chroma_db_pypdf7_build.json`.

### Earlier results: 56 answerable questions

`chroma_db_normalization` (638 chunks), 56 questions, `k=10`, measured on 2026-10-28 with HNSW and again on 2026-11-06
with the exact ranking: every field of every question was identical (in those runs HNSW missed nothing).

| Metric | Vector search | With reranker (app default) |
|---|---|---|
| Evidence Hit@1 | 39/56 | 51/56 |
| Evidence Hit@3 | 51/56 | 55/56 |
| Evidence Hit@10 | 55/56 | 55/56 |
| Evidence MRR | 0.808 | 0.944 |
| Correct chunk reaches Gemini | 51/56 | 55/56 |
| Page Hit@3 | 54/56 | 55/56 |
| Rerank time per question (CPU, 10 candidates) | — | about 2.1–2.5 s mean |

Per file (evidence Hit@1, vector search → reranker): Acil 8/10 → 10/10, İSG 7/10 → 10/10, Kan 8/11 → 10/11,
MEB 16/25 → 21/25. The MEB row matches the earlier 25-question results.

Result files (`eval/old-results/`): `evidence_baseline_56q_k10.json` (vector search), `rerank_mminilm_c10_k10_prodflow.json` (app flow),
`rerank_mminilm_c10_k10.json` and `rerank_mminilm_c15_k10.json` (10 vs. 15 candidates). With 15 candidates q23 also
reaches Gemini (56/56) but reranking takes about 3.7 s. `BAAI/bge-reranker-v2-m3` was tried and dropped as too slow
on CPU.

HNSW recall@10 (2026-11-06, one opening): answerable 56/56 questions complete; near-domain unanswerable 27/28 (n04
missed the chunk ranked 2nd, which passes e5 0.72; the reranker threshold rejects the question either way);
out-of-domain 10/11 (n40, 6th). No miss changed whether a question reaches Gemini. Misses vary between openings.

## Limits of these numbers

- The e5 threshold (0.72) lets almost all 10 candidates of answerable questions through (9.96 on average); the
  decision whether a question is answerable is made by the reranker threshold (see "Score thresholds").
- The metrics describe the exact ranking. The app uses HNSW, which can miss a near chunk after the database is
  reopened (`notes.md` item 41); how often, and whether it changes the outcome, is in the HNSW recall fields. The
  recall depth is the app's candidate depth; misses further down are not visible unless `--recall-depth` is raised.
- Scores are computed in float64 from float32 vectors and can differ from Chroma's in the last digits (about 1e-7);
  unrounded `top_e5` / `evidence_e5` values in older result files differ by that much.
- Rerank times are from a local 8-core CPU; the Docker container is limited to 2 CPUs.
