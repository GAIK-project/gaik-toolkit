# RAG Evaluation

Evaluates both steps of a RAG pipeline: whether the right passages are found, and whether the final answer is correct.

- **Questions with known answers** ([`evaluate_workflow.py`](evaluate_workflow.py)): runs GAIK's `RAGWorkflow` on 30 questions and scores the passages and the answers. See the [results](#3-results).
- **Coverage of a target text** ([`evaluate_standalone.py`](evaluate_standalone.py)): token-level, rank-aware and n-gram metrics for a set of retrieved chunks, with no LLM calls.

---

## 1. Evaluation Metrics

### 1.1 List of Metrics

**Questions with known answers (7 metrics):**

| Metric | What it measures | Checked by |
|--------|------------------|------------|
| **All evidence found** | The retrieved passages contain every fact the answer needs | Code |
| **First passage right** | The top passage contains at least one of those facts | Code |
| **MRR** | How high the first right passage is ranked, on average (1.0 = always first) | Code |
| **Correct answers** | The answer gives the facts of the known answer and nothing that conflicts with them | Judge model |
| **Correctly declined** | For a question the documents do not answer, the system says so and invents nothing | Judge model |
| **Supported by the passages** | Every statement in the answer is in the retrieved passages or follows from them | Judge model |
| **Evidence cited** | The passages cited in the answer contain the facts it needs | Code |

Code finds the evidence by exact quote. The judge model only answers yes or no; each question is asked three times and the majority counts.

**Coverage of a target text:** 15 deterministic metrics in four groups:

**Token Coverage (3 metrics):**
- Token Recall
- Retrieval Efficiency
- Token F1

**Coverage Structure (4 metrics):**
- Coverage Continuity
- Gap Count
- Mean Gap Size
- Chunk Redundancy

**Rank-Aware (4 metrics):**
- MRR (Mean Reciprocal Rank)
- Rank-Weighted Coverage
- Effective Chunk Ratio
- Min-K Full Coverage

**4-Gram Overlap (4 metrics):**
- 4-Gram Recall
- 4-Gram Precision
- 4-Gram F1
- 4-Gram IoU

### 1.2 Metric Descriptions

#### Token Recall

- Definition:
  - Fraction of target text tokens that are covered by at least one retrieved chunk.
- Formula:

```text
Token Recall = Unique Covered Tokens / Total Target Tokens
```

- Business interpretation:
  - High recall means the retrieved chunks collectively contain most of the relevant information.
  - A low recall means important parts of the source passage are missing from retrieval.

#### Retrieval Efficiency

- Definition:
  - How much new coverage is gained per retrieved token — penalizes redundant retrieval.
- Formula:

```text
Retrieval Efficiency = Unique Covered Tokens / Total Retrieved Tokens
```

- Business interpretation:
  - High efficiency means the retrieved chunks are dense in relevant content with little redundancy.
  - Low efficiency indicates the system is retrieving many tokens but most are repeated or irrelevant.

#### Token F1

- Definition:
  - Harmonic mean of Token Recall and Retrieval Efficiency.
- Formula:

```text
Token F1 = 2 · Recall · Efficiency / (Recall + Efficiency)
```

- Business interpretation:
  - The primary single-number summary of retrieval quality. Balances coverage and precision.

#### Coverage Continuity

- Definition:
  - Length of the longest contiguous span of covered target tokens, normalized by target length.
- Formula:

```text
Coverage Continuity = Max Contiguous Covered Run / Total Target Tokens
```

- Business interpretation:
  - High continuity means chunks cover the target passage in a coherent, unbroken span.
  - Low continuity with high recall means coverage is scattered — the answer may feel fragmented.

#### Gap Count

- Definition:
  - Number of internal uncovered gaps within the covered region of the target.
- Business interpretation:
  - Each gap represents a stretch of the target that no retrieved chunk covers.
  - Lower is better; zero gaps with high recall means complete contiguous coverage.

#### Mean Gap Size

- Definition:
  - Average size of internal gaps in tokens.
- Business interpretation:
  - Large mean gaps indicate that important stretches of the target passage are being skipped.

#### Chunk Redundancy

- Definition:
  - Fraction of matched tokens that overlap with tokens already covered by earlier chunks.
- Formula:

```text
Chunk Redundancy = (Total Matched Tokens − Unique Covered Tokens) / Total Matched Tokens
```

- Business interpretation:
  - High redundancy means many retrieved chunks repeat content already covered by earlier-ranked chunks.
  - Use to evaluate reranking effectiveness and chunk deduplication.

#### MRR (Mean Reciprocal Rank)

- Definition:
  - Reciprocal of the rank of the first chunk that matches the target.
- Formula:

```text
MRR = 1 / Rank of First Matching Chunk
```

- Business interpretation:
  - MRR = 1.0 if the best-ranked chunk already matches. Lower values mean relevant content appears deeper in the ranked list.

#### Rank-Weighted Coverage

- Definition:
  - Average cumulative coverage across all ranks — rewards systems that surface relevant content early.
- Formula:

```text
Rank-Weighted Coverage = Σ(cumulative_coverage_at_rank_k) / N_chunks
```

- Business interpretation:
  - Higher values mean coverage builds up quickly with the first few chunks rather than slowly across many.

#### Effective Chunk Ratio

- Definition:
  - Fraction of retrieved chunks that contribute at least one new covered token.
- Formula:

```text
Effective Chunk Ratio = Chunks with New Coverage / Total Chunks
```

- Business interpretation:
  - Low ratio means many retrieved chunks are fully redundant.

#### Min-K Full Coverage

- Definition:
  - The minimum number of top-ranked chunks needed to reach the same total coverage as the full retrieved set.
- Business interpretation:
  - Lower values mean the retrieval is efficient — a small number of top chunks is enough.
  - If Min-K = total chunks, every chunk is necessary; if Min-K = 1, the top chunk alone covers everything.

#### 4-Gram Recall, Precision, F1, IoU

- Definition:
  - Set-based overlap metrics computed over 4-grams (sequences of 4 consecutive tokens) from target and retrieved texts.
- Formulas:

```text
4-Gram Recall    = |Target ∩ Retrieved| / |Target|
4-Gram Precision = |Target ∩ Retrieved| / |Retrieved|
4-Gram F1        = 2 · Recall · Precision / (Recall + Precision)
4-Gram IoU       = |Target ∩ Retrieved| / |Target ∪ Retrieved|
```

- Business interpretation:
  - N-gram metrics capture phrase-level overlap, not just individual token matches.
  - Useful for detecting whether the retrieval preserves multi-word expressions and domain terminology.

---

## 2. Evaluation Tools / Code

### 2.1 Python Scripts

- **`evaluate_workflow.py`**
  - Runs `RAGWorkflow` on the questions in `data/halden/questions.json` with four search settings, and saves the answers, passages and verdicts in `results/`.
  - Tests the judge with `--check-judge`, and prints the result tables from the saved files with `--summary`.

- **`rag_eval.py`**
  - Contains `compute_retrieval_metrics(target_text, chunks)` — the standalone evaluation function.
  - Also contains the full GAIK benchmark pipeline (`run_benchmark()`) for evaluating a config grid (embedding model × chunking strategy × retriever) against a CSV test dataset.

- **`evaluate_standalone.py`**
  - Simple runner script that loads `data/target.txt` and all `.txt` files from `data/chunks/` in sorted order, runs `compute_retrieval_metrics()`, and prints a formatted report.
  - Contains `compute_retrieval_metrics()` inlined — no imports from `rag_eval.py` and no external dependencies. Runs with Python standard library only.
  - Intended as a starting point; modify the paths to point to your own data.

### 2.2 Python Dependencies

For `evaluate_workflow.py`:
- `gaik[rag-workflow-text]`, newer than 0.18.0 for the multilingual reranker setting, with the extras of the answer and judge providers
- `python-dotenv`, and `sentence-transformers` for the two reranker settings

For `evaluate_standalone.py` (standalone use):
- No external packages required — pure Python standard library.

For `rag_eval.py` full benchmark mode:
- `pandas` — test dataset loading and results output
- `python-dotenv` — API key management
- GAIK RAG components (`src.rag_engine`, `src.data_processor`, `src.config`, `src.models`) — provided by the GAIK toolkit

### 2.3 Sample Data

**Questions with known answers:** `data/halden/questions.json` has 30 questions about two documents of an invented company, an employee handbook and a workplace guide ([the demo's example documents](../../../implementation_layer/toolkit_demo_app/public/rag-example/)). Each question has its known answer, the quotes that prove it, and a wrong answer that is used only to test the judge.

| Type of question | Questions |
|------------------|----------:|
| Single fact | 8 |
| Value in a table | 6 |
| Several facts or a calculation | 6 |
| Asked in Finnish, documents in English | 5 |
| Not answered in the documents | 5 |

**Standalone evaluation:** the `data/` folder also contains sample files for running it immediately:

```
data/
├── target.txt              — gold/ground-truth passage (what the retriever should cover)
└── chunks/
    ├── chunk_1.txt         — highest-ranked retrieved chunk
    ├── chunk_2.txt         — second-ranked chunk
    └── chunk_3.txt         — third-ranked chunk
```

The sample target and chunks describe a RAG pipeline to demonstrate the metrics. **Replace these files with your own data** to evaluate your RAG retrieval. See the [Customization Guide](#customization-guide) below.

---

## 3. Results

Measured in December 2026 with `RAGWorkflow(parser="text")`: 63 indexed passages, the five best passages per question, `text-embedding-3-small` for search and GPT-6 Luna for the answers. Claude Sonnet 5.6 was the judge. Every setting was run three times.

### 3.1 Passages Found

The 25 questions that the documents answer. The result was the same in all three runs.

| Search setting | All evidence found | English questions | Finnish questions | First passage right | MRR |
|----------------|-------------------:|------------------:|------------------:|--------------------:|----:|
| Semantic (default) | 24/25 | 19/20 | 5/5 | 15/25 | 0.77 |
| Hybrid | 24/25 | 19/20 | 5/5 | 10/25 | 0.63 |
| Default reranker (English) | 21/25 | **20/20** | 1/5 | 19/25 | 0.79 |
| Multilingual reranker | **25/25** | **20/20** | **5/5** | **22/25** | **0.93** |

- *Default reranker*: `ms-marco-MiniLM-L-12-v2`, used when `retriever_rerank=True`.
- *Multilingual reranker*: `mmarco-mMiniLMv2-L12-H384-v1`, set with `retriever_rerank_model`.

### 3.2 Final Answers

Three numbers are the three runs; one number means that all three were the same.

| Search setting | Correct answers | Correctly declined | Supported by the passages | Evidence cited |
|----------------|----------------:|-------------------:|--------------------------:|---------------:|
| Semantic (default) | 24, 24, 24 of 25 | 5/5 | 29, 30, 29 of 30 | 24/25 |
| Hybrid | 24, 23, 23 of 25 | 5/5 | 30, 29, 29 of 30 | 24/25 |
| Default reranker (English) | 21, 21, 21 of 25 | 5/5 | 30, 29, 29 of 30 | 21/25 |
| Multilingual reranker | **25, 25, 25 of 25** | 5/5 | 30, 29, 30 of 30 | **25/25** |

### 3.3 Key Findings

- **When the right passage is found, the answer is almost always correct**: Every run answered
  wrongly only where the evidence was not found, except for one question in two hybrid runs
- **The default reranker does not work for Finnish questions**: It is trained on English. The
  right passage was lost for 4 of the 5 Finnish questions, although search without it found all five
- **A multilingual reranker gave the best result**: It found all the evidence and all its
  answers were correct, in English and in Finnish
- **Hybrid search did not help here**: It found as much as semantic search, but put the right
  passage first less often
- **Nothing was invented for unanswerable questions**: All five were declined in every run

### 3.4 What Went Wrong

| Question | Setting | Problem |
|----------|---------|---------|
| How many free counselling sessions can I get? | Semantic | The passage on counselling was not among the first five; the system said that it did not know |
| What is the full daily allowance for Germany? | Hybrid | The table was not found; the system said that it did not know |
| What must I do before taking a customer to lunch? | Hybrid, 2 of 3 runs | The passages were found, but the answer said that no registration is needed for lunch |
| Four of the five Finnish questions | Default reranker | The reranker moved the right passage out of the first five |
| When is the company bonus paid in 2026? | All settings, some runs | Right date and amount, but called "the 2026 bonus", although the documents say that it is paid for the previous year |

### 3.5 Can the Judge Be Trusted?

The judge was tested on known and deliberately wrong answers to the same 30 questions:

| Test | Result |
|------|-------:|
| Known answers accepted as correct | 30/30 |
| Wrong answers rejected as not correct | 30/30 |
| Wrong answers found not supported by the passages | 30/30 |

### 3.6 Limitations

- The test is small: with 25 questions, one question is 4 percentage points. The difference between semantic search and the multilingual reranker is one question in answers; it is clearer in the ranking.
- The two documents are short, clear and in English. Results on long, scanned or Finnish documents can differ.
- The questions and known answers were drafted by an AI assistant from the documents, and have not yet been approved by a person.

---

## 4. Performance Issues

- **Low token recall** — the retrieved chunks are missing significant portions of the relevant passage. Common causes: chunk size too small, similarity top-k too low, or embedding model not suited to the domain.
- **High chunk redundancy** — multiple retrieved chunks repeat the same content. Common causes: dense overlapping chunks, insufficient reranking, or a document that is naturally repetitive.
- **High gap count** — coverage is scattered across the target passage. Common cause: the relevant content spans multiple non-adjacent sections that are split across different chunks.
- **Low MRR** — relevant content only appears in lower-ranked chunks. Common cause: the embedding model or retriever is not ranking the most relevant chunk first.
- **Low 4-gram metrics with reasonable token recall** — individual tokens are covered but key phrases are fragmented across different chunks. Common cause: chunk boundaries cutting through important multi-word expressions.

---

## 5. Improvement Strategies

### 5.1 Mapping Table: Issues → Improvement Strategies

| Performance issue | Improvement strategy |
|------------------|----------------------|
| Low token recall | Increase `similarity_top_k`; try a larger or domain-adapted embedding model; use hierarchical chunking |
| High chunk redundancy | Add a deduplication step after retrieval; reduce `chunk_overlap`; use reranking to select diverse chunks |
| High gap count | Use larger chunk sizes to keep related content together; try hierarchical chunking strategies |
| Low MRR | Tune the embedding model; add a reranker; use hybrid retrieval (dense + sparse) |
| Low 4-gram metrics | Reduce chunk size to avoid phrase fragmentation; use smaller overlap to reduce boundary artifacts |
| Low coverage continuity | Prefer `automerging` retriever for hierarchical chunks; increase `rerank_top_n` |

---

## Reproduction Notes (Usage Guide)

### Running the questions with known answers

```bash
cd evaluation_layer/eval_methods/RAG_eval
python evaluate_workflow.py --summary                 # tables from the saved results, no model calls
python evaluate_workflow.py --runs 3 --results my_results --env-file /path/to/.env
python evaluate_workflow.py --check-judge --results my_results --env-file /path/to/.env
```

Finished runs in the results folder are not repeated. Choose other models with `--provider`, `--model`, `--judge-provider` and `--judge-model`; use a judge from another provider than the answer model. For your own documents, write a file like `data/halden/questions.json` and pass it with `--questions`.

### Running the standalone evaluation

```bash
cd evaluation_layer/eval_methods/RAG_eval
python evaluate_standalone.py
```

The script reads `data/target.txt` as the ground truth and all `.txt` files in `data/chunks/` in sorted filename order as the ranked retrieved chunks, then prints a full metrics report.

**Sample output:**

```
Target text : 97 words
Chunks loaded: 3 (from data/chunks/)
  Chunk 1: chunk_1.txt — 38 words
  Chunk 2: chunk_2.txt — 34 words
  Chunk 3: chunk_3.txt — 35 words

============================================================
RETRIEVAL EVALUATION RESULTS
============================================================

--- Token Coverage ---
  token_recall         : 0.9200   (fraction of target tokens covered)
  retrieval_efficiency : 0.8400   (coverage per retrieved token)
  token_f1             : 0.8780   (harmonic mean of recall and efficiency)

--- Coverage Structure ---
  coverage_continuity  : 0.7600   (longest contiguous covered span / target)
  gap_count            : 2        (internal uncovered gaps)
  mean_gap_size        : 3.5000   (average gap length in tokens)
  chunk_redundancy     : 0.2300   (fraction of matched tokens that are duplicates)

--- Rank-Aware ---
  mrr                  : 1.0000   (mean reciprocal rank of first hit)
  rank_weighted_cov    : 0.8900   (avg cumulative coverage over all ranks)
  effective_chunk_ratio: 1.0000   (fraction of chunks that add new coverage)
  min_k_full_coverage  : 3        (fewest top-k chunks for full coverage)

--- 4-Gram Overlap ---
  4gram_recall         : 0.8600
  4gram_precision      : 0.7900
  4gram_f1             : 0.8200
  4gram_iou            : 0.6900   (intersection over union)
============================================================
```

---

## Customization Guide

### Using your own target text and retrieved chunks

1. Replace `data/target.txt` with your gold/ground-truth passage — this is the text that a perfect retrieval should cover. In a RAG evaluation context, this is typically the reference answer's source passage or a manually annotated citation segment.

2. Place your retrieved chunks as individual `.txt` files in `data/chunks/`, named so they sort in ranked order:
   - `chunk_1.txt` — best-ranked chunk (highest similarity score)
   - `chunk_2.txt` — second-ranked
   - `chunk_3.txt` — third-ranked
   - ... and so on

3. Run `python evaluate_standalone.py`.

### Using `compute_retrieval_metrics()` directly in your own code

```python
from evaluate_standalone import compute_retrieval_metrics

target_text = "The target passage text..."
chunks = [
    "First retrieved chunk text...",
    "Second retrieved chunk text...",
    "Third retrieved chunk text...",
]

# Chunks must be in ranked order — best ranked first
metrics = compute_retrieval_metrics(target_text, chunks)

print(f"Token Recall : {metrics['token_recall']:.4f}")
print(f"Token F1     : {metrics['token_f1']:.4f}")
print(f"MRR          : {metrics['mrr']:.4f}")
print(f"4-Gram IoU   : {metrics['4gram_iou']:.4f}")
```

**Parameters:**
- `target_text` (str) — the gold text the retrieval should cover
- `chunks` (list[str]) — retrieved chunks in ranked order (best first)
- `min_token_match` (int, default 4) — minimum consecutive token sequence to count as a match. Increase for stricter matching; decrease for short texts.
- `n_gram` (int, default 4) — n-gram size for set Jaccard metrics. Change to 3 for shorter texts.

### Running the full GAIK benchmark

The full benchmark (`run_benchmark()` in `rag_eval.py`) evaluates a config grid of embedding models, chunk sizes, and retriever strategies against a CSV test dataset. It requires:
- A test CSV with columns: `node`, `question`, `files`, `answer`, `citation`
- GAIK RAG infrastructure (`src.rag_engine`, `src.data_processor`, `src.config`)
- ChromaDB indices built for each config

Update the `CONFIGURATION` section at the top of `rag_eval.py` and run:

```bash
python rag_eval.py
```

Outputs are saved to `benchmark_results/results_detail.csv` (per-row scores) and `benchmark_results/results_summary.csv` (per-config means, ranked).

---

## Integration with GAIK Toolkit

### Evaluating GAIK RAG Retrieval

After retrieving chunks with GAIK's `RAGWorkflow` or `RAGEngine`, pass the results directly to `compute_retrieval_metrics()`:

```python
from evaluate_standalone import compute_retrieval_metrics
from gaik.software_modules.RAG_workflow import RAGWorkflow
from dotenv import load_dotenv

load_dotenv()

workflow = RAGWorkflow(stream=False)
workflow.index_documents(["document.pdf"])
result = workflow.ask("What is retrieval-augmented generation?")

# Use the gold citation as target_text
target_text = "Your manually annotated gold passage..."

# Retrieved chunks in ranked order
chunks = [document.page_content for document in result.documents]

metrics = compute_retrieval_metrics(target_text, chunks)
print(f"Token F1: {metrics['token_f1']:.4f}")
print(f"MRR:      {metrics['mrr']:.4f}")
```

### Supported Use Cases

This evaluation applies to any GAIK RAG workflow:

- **Semantic video search** — evaluating whether retrieved transcript segments cover the queried topic
- **Document Q&A** — measuring whether the right passage is retrieved for each question
- **Knowledge base interrogation** — assessing retrieval coverage across organizational document corpora

---

## Installation & Setup

### 1. Install Dependencies (standalone mode)

No external packages required for `evaluate_standalone.py`. Run directly:

```bash
cd evaluation_layer/eval_methods/RAG_eval
python evaluate_standalone.py
```

### 2. Install Dependencies (full benchmark mode)

```bash
pip install -r requirements.txt
```

Set your API key in `.env`:

```bash
AZURE_API_KEY=your-azure-api-key
AZURE_ENDPOINT=https://your-resource.openai.azure.com/  # only for OpenAITextEmbedding3Large
```

---

## Related Resources

- **GAIK RAG Components**: [guidance_layer/docs/software_components/](../../../guidance_layer/docs/)
- **RAG Evaluation — Website**: [gaik-project.github.io/gaik-toolkit/evaluation-layer/rag-eval](https://gaik-project.github.io/gaik-toolkit/evaluation-layer/rag-eval/)
- **Extraction Evaluation**: [../extraction_eval/README.md](../extraction_eval/README.md)
- **Evaluation Methods Overview**: [../README.md](../README.md)
- **Project Website**: [gaik.ai](https://gaik.ai)
- **GitHub**: [github.com/GAIK-project/gaik-toolkit](https://github.com/GAIK-project/gaik-toolkit)
