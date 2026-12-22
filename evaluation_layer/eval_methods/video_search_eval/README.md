# Video Search Evaluation

Retrieval-quality evaluation for semantic video search — does the right moment in
the right lecture come back near the top when a user asks a natural-language
question? Measured in Finnish against an answer key of long questions and short
terms (September 2026).

> The full evaluation harness, dataset, and run history live in a separate,
> internal **gaik-evals** repository (`projects/qadental-video-search`). This page
> summarises the method and the current numbers; that repo is the source of truth
> and the place to reproduce them.

---

## 1. Evaluation Metrics

### 1.1 List of Metrics

The evaluation scores each query at the segment level using standard
information-retrieval metrics:

- Hit@K (K = 1, 5, 10)
- MRR (Mean Reciprocal Rank)
- Recall@K
- Video Hit@1

The runner also reports NDCG@K and segment-NDCG@K. They are not published here:
NDCG counts every hit that overlaps an expected passage, while the ideal ranking
counts each passage once, so values can exceed 1.

### 1.2 Metric Descriptions

#### Hit@K

- Definition:
  - Fraction of queries where at least one relevant segment appears in the top K results.
- Formula:

```text
Hit@K = (queries with ≥1 relevant hit in top K) / (total queries)
```

- Components:
  - A returned hit is "relevant" when `relevance ≥ 2` after matching (same video + time overlap).
- Business interpretation:
  - `Hit@1` = how often the very first result is already right.
  - `Hit@10` = how often the right moment is anywhere on the first page.
  - `Hit@10` ≥ `Hit@5` ≥ `Hit@1` always; a large `Hit@10`/`Hit@1` gap means the right lecture moment is found but not ranked first.
- Reference values: No universal thresholds; higher is better.

#### MRR (Mean Reciprocal Rank)

- Definition:
  - Average of `1 / rank` of the first relevant hit per query (0 if none in the top K).
- Formula:

```text
MRR = mean( 1 / rank_of_first_relevant_hit )
```

- Business interpretation:
  - Rewards putting a relevant result early. `1.0` = always rank 1, `0.5` ≈ typically rank 2, `0.33` ≈ rank 3. Only cares about the first relevant hit.
- Reference values: No universal thresholds; higher is better.

#### Recall@K

- Definition:
  - Of all the relevant expected segments for a query, the fraction whose content was retrieved somewhere in the top K.
- Formula:

```text
Recall@K = found_relevant_segments / total_relevant_expected
```

- Business interpretation:
  - Completeness/coverage. High `Hit@K` but low `Recall@K` means "we find *a* good moment but miss the *other* good moments."
- Reference values: No universal thresholds; higher is better.

#### Video Hit@1

- Definition:
  - Fraction of queries where the first video in the results is a relevant one.
- Business interpretation:
  - Whether the user is shown the right lecture first.
- Reference values: No universal thresholds; higher is better.

---

## 2. Evaluation Tools / Code

### 2.1 Python Scripts

The runnable scripts live in the internal **gaik-evals** repo
(`projects/qadental-video-search/scripts/`):

- **`run_search_eval.py`**
  - Search API client + scorer. Fans out over query × language, POSTs to the live `/api/search`, matches returned hits to the answer key, and computes Hit@K / MRR / Recall@K / Video Hit@1.
  - Input: `ground-truth/queries.json` + live API → Output: `results/latest.md` + `results/_summary.json`.
- **`compare_search_modes.py`**, **`rerank_bench.py`**, **`chunk_size_bench.py`**, **`finnish_morphology_bench.py`**, **`run_seek_eval.py`**
  - The studies behind section 3: search modes, rerankers, passage length, Finnish word forms and playback start.
- **`bench_embeddings.py`**
  - In-memory embedding-model comparator — scores candidate embedding models against the same answer key without reindexing the production database.
- **`generate_ground_truth.py`**
  - Builds the answer key: an LLM proposer reads each lecture's subtitles and proposes queries + evidence ranges; a separate LLM judge accepts / flags / discards each pair.
- **`translate_queries.py`**
  - Adds `en` and `sv` variants to each accepted Finnish query (natural search query, not a literal translation).
- **`download_srts.py`**
  - Stages Finnish SRT subtitle fixtures from the production DB + S3, recording a sha256 per file for idempotent regeneration.

### 2.2 Python Dependencies

The scoring runner needs only `requests` + `python-dotenv` (`uv sync` at the
gaik-evals repo root). Ground-truth regeneration/translation additionally needs
Azure OpenAI access via the OpenAI Agents SDK + LiteLLM.

### 2.3 Reproducibility Inputs

Committed in the gaik-evals project:
- `ground-truth/queries.json` - 70 annotated long questions (and 18 unannotated customer queries).
- `ground-truth/short-queries.json` - 15 annotated short terms (and 5 smoke tests).
- `ground-truth/srt/` - subtitle fixtures the labels are made from.
- `results/` - one folder per study, with per-query scores.

---

## 3. Evaluations / Comparisons

### 3.1 Evaluation Setup / Context

- Domain: QAdental, transcribed Finnish dental lectures.
- Content: 54 videos (39 hours), 48 of them with subtitles, about 2,000 passages of roughly one minute.
- Long set: 70 questions; 67 proposed from the subtitles by a model and accepted by a judge model (`gpt-5.1`), 3 labelled by hand from customer reports.
- Short set: 15 clinical and brand terms; relevant videos judged by hand, passages matched by text (which favours keyword matching at passage level).
- Matching: same video and overlapping time span, tolerance ±2 s; a passage counts when its relevance is 2.
- Pipeline: semantic search (`text-embedding-3-large`, pgvector) and Postgres keyword search, fused with Reciprocal Rank Fusion.

### 3.2 Search Modes

Live API, build 165, reranker off, `k = 10`, 28 September 2026. Best value per query set in **bold**.

| Query set | Search mode | Video Hit@1 | Hit@1 | Hit@5 | MRR | Recall@10 |
|-----------|-------------|-------------|-------|-------|-----|-----------|
| Long (70) | Hybrid | 0.743 | **0.529** | **0.800** | **0.647** | **0.874** |
| Long (70) | Semantic | **0.829** | **0.529** | **0.800** | 0.643 | 0.852 |
| Long (70) | Keyword | 0.457 | 0.243 | 0.557 | 0.381 | 0.640 |
| Short (15) | Hybrid | **1.000** | **0.933** | **1.000** | **0.967** | **0.637** |
| Short (15) | Semantic | 0.600 | 0.533 | 0.933 | 0.722 | 0.482 |
| Short (15) | Keyword | 0.800 | 0.800 | **1.000** | 0.863 | 0.547 |

### 3.3 Reranking

Live API, build 166, hybrid search, top 5 passages reranked, 70 long questions.

| Reranker | Video Hit@1 | Hit@1 | Hit@5 | MRR | Median response time |
|----------|-------------|-------|-------|-----|----------------------|
| None | 0.743 | 0.543 | 0.800 | 0.654 | **1.8 s** |
| `mmarco-mMiniLMv2-L12-H384-v1` (CPU) | 0.829 | 0.600 | 0.800 | 0.689 | 2.3 s |
| `Qwen3-Reranker-8B` (LUMI GPU) | **0.900** | **0.714** | 0.800 | **0.757** | 2.5 s |

On the 15 short terms, Hit@1 is 0.933 without a reranker and 1.000 with either one.
Reranking the top 30 instead lowered short-term Hit@1 in offline tests.
The LUMI GPU service is tied to the project allocation; `mmarco` is the fallback.

### 3.4 Key Findings / Observations

- **Hybrid search is the safe choice.** Semantic search alone picks the right video more often for long questions, but is much weaker on short terms.
- **Reranking improves the first result**, at about 0.5-0.7 s more response time. Hit@5 is unchanged because only the first five passages are reordered.
- **Playback start (offline replay, 67 long questions):** jumping to the best matching subtitle cue raised starts within 15 s before the answer (or inside it) from 0.254 to 0.448.
- **Passage length (offline replay):** 40-60 s passages did at least as well on playback start after seeking (0.448-0.493) as shorter or longer ones (0.403-0.448); 20 s passages were found less often.
- **Finnish word forms:** on 15 inflected terms, Voikko lemmas with a Snowball fallback raised keyword-only Hit@1 from 4/15 to 10/15; hybrid stayed at 12/15.

### 3.5 Earlier Results

Results published here before (June 2026, 237 queries in Finnish, English and
Swedish) were measured on a video library that has since been replaced, while the
keyword half of hybrid search returned nothing. They are not comparable and have
been removed. English and Swedish search has not been measured on the current library.

---

## 4. Performance Issues (Errors)

### 4.1 List of Common Error Categories

| Error Type | Description | Examples | Why / Fix Strategy |
|-----------|-------------|----------|--------------------|
| **Ranking-position miss** | Correct passage is retrieved but not ranked first | Long set without reranker: Hit@5 0.80, Hit@1 0.54 | Rerank the top 5 |
| **Playback starts away from the answer** | Right passage, wrong starting point | Fewer than half of long questions start close to the answer | Subtitle-cue seek; test paraphrased queries |
| **Inflected term missed** | Prefix matching cannot follow stem changes | *juurihoito* → *juurihoidossa*; 5/15 terms get no keyword results | Lemmatisation or stemming; confirm the gain in hybrid mode first |

### 4.2 Side-by-Side Input-Output Examples

_N/A — to be completed._

---

## 5. Improvement Strategies

### 5.1 High-Level Improvement Strategies

- Keep hybrid search with a narrow reranking window.
- Add queries from real users and grow the short-term set; with 15 terms one query is 6.7 percentage points.
- Fix the NDCG calculation before reporting it again.
- Measure English and Swedish queries on the current library.

### 5.2 Mapping Table: Performance Issues → Improvement Strategies

| Performance issue / error | Improvement strategy |
|--------------------------|----------------------|
| Ranking-position miss | Rerank the top 5 passages |
| Playback starts away from the answer | Subtitle-cue seek and 40-60 s passages |
| Inflected term missed | Test lemmatisation or stemming in the production hybrid search |

---

## Reproduction Notes (Usage Guide)

All commands run from the **gaik-evals** repo root, with `SEARCH_API_KEY` in `.env`.
Without `--label`, the runner overwrites `results/latest.md`.

```bash
# long questions, hybrid, no reranker
uv run python projects/qadental-video-search/scripts/run_search_eval.py \
    --rerank off --label hybrid-long

# short terms, keyword only
uv run python projects/qadental-video-search/scripts/run_search_eval.py \
    --queries projects/qadental-video-search/ground-truth/short-queries.json \
    --mode keyword --label keyword-short

# smoke run, no answer key needed
uv run python projects/qadental-video-search/scripts/run_search_eval.py --smoke
```

The API honours `--rerank` only for callers it allows to choose.

---

## Integration with GAIK Toolkit

### Evaluating a semantic-search deployment

This eval treats the search service as a black box behind its REST API, so the
same harness works for any deployment built on GAIK's pgvector / RAG retrieval
components. Point the runner at your endpoint:

```text
POST https://<your-search-host>/api/search
Headers:  Authorization: Bearer <SEARCH_API_KEY>
          Content-Type: application/json
Body:     { "query": "fluoride and xylitol", "k": 8, "searchMode": "hybrid" }
```

To assess retrieval *coverage* at the chunk level instead (no live API), pair this
with the deterministic [RAG Evaluation](../RAG_eval/README.md) suite.

### Supported Use Cases

- **Semantic video search** — natural-language search over transcribed lecture / webinar / meeting recordings.
- **Knowledge-base search** — measuring whether the right passage surfaces near the top for a user question.
- **Multilingual retrieval QA** — comparing per-language retrieval quality on a single-language corpus.

---

## Installation & Setup

### 1. Install Dependencies

The harness lives in the internal **gaik-evals** repository; the steps below
assume you have access to it.

```bash
git clone <gaik-evals-repo-url>
cd gaik-evals
uv sync
```

### 2. Configure API Access

Set `SEARCH_API_KEY` (Bearer token for the search API) in the repo-root `.env`;
optionally `SEARCH_BASE` to override the API URL. Ground-truth regeneration /
translation additionally needs `AZURE_API_KEY` + `AZURE_RESOURCE_NAME`. A missing
key skips that step rather than erroring.

---

## Related Resources

- **Evaluation harness & dataset**: internal **gaik-evals** repository (`projects/qadental-video-search`)
- **Use case — Semantic Video Search**: [/use-cases/semantic-video-search](https://gaik-project.github.io/gaik-toolkit/use-cases/semantic-video-search)
- **RAG Evaluation (chunk-level coverage)**: [../RAG_eval/README.md](../RAG_eval/README.md)
- **Evaluation Methods Overview**: [../README.md](../README.md)
- **Project Website**: [gaik.ai](https://gaik.ai)
- **Documentation**: [https://gaik-project.github.io/gaik-toolkit/](https://gaik-project.github.io/gaik-toolkit/)
