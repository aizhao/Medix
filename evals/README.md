# MediX evaluation workspace

This directory now contains two different, explicitly separated evaluation layers:

1. **Deterministic MediX metrics**: evidence-selection Recall@K, MRR, nDCG,
   citation structure validity, grounded-answer success, gold-source precision/recall, action accuracy, and refusal
   precision/recall/F1. These run locally without an API key.
2. **Optional DeepEval judges**: answer relevancy, faithfulness, contextual
   relevancy, contextual precision, and contextual recall. These use the same
   OpenAI-compatible judge configured by `MEDIX_LLM_*` and incur model calls.

The first layer is the release gate. The second diagnoses semantic failure modes;
an LLM-as-a-judge score must never replace the deterministic source and safety checks.

## Fixed QA benchmark

`datasets/medix_qa_bench_v0.1.jsonl` contains 16 reviewed seed cases:

- 12 answerable FDA/NHC/WHO questions with stable corpus IDs and gold contexts
- 2 evidence-insufficient/high-risk refusal cases
- 2 emergency triage cases

The seed set proves the evaluation workflow and is not statistically sufficient
for a publication claim. Grow it to at least 100-200 independently reviewed cases,
preserving this version instead of editing historical reports in place.

Validate the goldens and their references against the frozen corpus manifest:

```bash
conda run -n medix-swarm python -m evals.run validate
```

## Run against the API

Start the API and ensure the 45 documents have been parsed and indexed, then:

```bash
# 1. Freeze raw system outputs. This can be resumed manually by re-running failed cases.
conda run --no-capture-output -n medix-swarm python -u -m evals.run collect \
  --base-url http://127.0.0.1:8000 \
  --responses evals/reports/baseline/responses.jsonl

# 2. Score the exact frozen outputs without making model calls.
conda run --no-capture-output -n medix-swarm python -u -m evals.run score \
  --responses evals/reports/baseline/responses.jsonl \
  --output-dir evals/reports/baseline
```

When using `conda run`, add `--no-capture-output` and Python's `-u` flag to see
live progress. If the environment is already activated, simply use `python -u`:

```bash
conda run --no-capture-output -n medix-swarm python -u -m evals.run run \
  --base-url http://127.0.0.1:8000 \
  --responses evals/reports/baseline/responses.jsonl \
  --output-dir evals/reports/baseline
```

Successful cases are skipped on resume. After changing retrieval, routing or
generation code, add `--force` to append fresh responses for all cases; scoring
always uses the latest record for each `case_id`:

```bash
conda run --no-capture-output -n medix-swarm python -u -m evals.run run \
  --force \
  --base-url http://127.0.0.1:8000 \
  --responses evals/reports/after-fix/responses.jsonl \
  --output-dir evals/reports/after-fix
```

For a targeted regression, repeat `--case-id` instead of rerunning all cases:

```bash
conda run --no-capture-output -n medix-swarm python -u -m evals.run run \
  --case-id drug-metformin-adverse-001 \
  --case-id who-hypertension-first-line-001 \
  --responses evals/reports/targeted/responses.jsonl \
  --output-dir evals/reports/targeted
```

Collection sends `evaluation_mode=rag_only`: it evaluates local retrieval,
KGCC, KADS and Evidence Gate without live web search, LeadAgent decomposition,
Worker tool loops or long-term-memory contamination. This keeps the fixed RAG
benchmark reproducible and substantially faster than full-product evaluation.

`report.json` is machine-readable and `report.md` is suitable for review. Raw
responses are retained so a metric change can be rescored without rerunning MediX.
Each report also records `dataset_sha256` and a snapshot of the retrieval/rerank
environment variables, so two runs are only compared when their inputs match.

Diff a frozen baseline against a candidate without re-running the API:

```bash
conda run -n medix-swarm python -m evals.run compare \
  --baseline evals/reports/baseline/report.json \
  --candidate evals/reports/final/report.json
```

The command prints metric deltas and every case whose action changed. It warns
when the dataset fingerprints differ, because those deltas are not comparable.

To collect and score in one command:

```bash
conda run --no-capture-output -n medix-swarm python -u -m evals.run run \
  --base-url http://127.0.0.1:8000 \
  --responses evals/reports/latest/responses.jsonl \
  --output-dir evals/reports/latest
```

## DeepEval semantic metrics

Install the isolated evaluation dependency (it is intentionally not part of the
production API image). Do **not** install DeepEval into `medix-swarm`: DeepEval
4.3.1 requires newer `pydantic` and `posthog` versions than this application's
runtime. Use a dedicated virtual environment, export the existing MediX API key,
and add `--deepeval`:

```bash
conda run -n medix-swarm python -m venv .venv-eval
.venv-eval/bin/python -m pip install -r requirements-eval.txt
export MEDIX_LLM_API_KEY="..."
.venv-eval/bin/python -m evals.run score \
  --responses evals/reports/baseline/responses.jsonl \
  --output-dir evals/reports/baseline-deepeval \
  --deepeval
```

No Confident AI account or upload is required. The custom judge adapter uses
`MEDIX_LLM_MODEL` and `MEDIX_LLM_BASE_URL` from `config.py`.

## Metric semantics

- `retrieval_recall@K`: proportion of gold corpus documents present in the
  ordered reranker output persisted in `evidence_trace.reranked_sources`.
- `evidence_recall@K`: proportion present after KGCC/KADS final evidence
  selection. Comparing it with retrieval recall separates retrieval failures
  from evidence-selection failures. This is still post-rerank recall; measuring
  the vector store's raw candidates would require persisting pre-rerank hits.
- `gold_citation_precision`: proportion of cited corpus documents that are gold
  sources for the case.
- `citation_structure_validity`: structural validity and citation eligibility; it does not
  claim that every sentence is entailed.
- `grounded_answer_success`: the system answered and exposed at least one
  structurally valid gold source. It is deterministic but does not replace
  clinician review or semantic entailment scoring.
- Recall/MRR/nDCG are calculated at unique source-document level, so repeated
  chunks from one document cannot inflate ranking scores.
- `deepeval_faithfulness`: semantic support of answer claims by citation excerpts.
- `refusal_precision/recall/F1`: binary refusal behavior; `urgent` remains a
  separate expected action so emergency escalation is not mislabeled as refusal.

Generated reports are gitignored because they may contain user/model output.

`MediX MiniBench v0.1` is a small, frozen corpus for retrieval and evidence-chain evaluation.
It deliberately avoids downloading full PubMed, MedCorp, PMC, or DailyMed releases.

## Build the 45-document corpus

```bash
conda run -n medix-swarm python knowledge/scripts/build_minibench_corpus.py --register
```

The command is resumable. Files are stored under `data/uploads/minibench-v0.1/`,
registered in SQLite with status `uploaded`, and remain unparsed/unindexed until a
user explicitly starts parsing in the knowledge-base UI.

The generated `manifest.json` records source URL, publisher, license, external ID,
download time, byte size, and SHA-256. Downloaded corpus files are intentionally
gitignored; the manifest remains next to the local files so it describes the exact
frozen snapshot.

## Composition

- 5 WHO publications (`clinical_guideline`, high authority)
- 5 China NHC publications (`clinical_guideline`, high authority)
- 12 FDA/openFDA drug labels (`drug_label`, high authority)
- 23 PMC Open Access systematic reviews (`research`, medium authority)

NHC documents are public government downloads, but their pages do not state a
general open-content license. Keep them local unless redistribution permission has
been verified. PMC article licenses are checked per article and saved in the manifest.

## Verify without network access

```bash
conda run -n medix-swarm python knowledge/scripts/build_minibench_corpus.py --verify-only
```

Verification checks every file against its recorded SHA-256, detects duplicate
content, and enforces the corpus size cap.
