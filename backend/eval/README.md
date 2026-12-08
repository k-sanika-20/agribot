# AgriBot benchmarks

Three small scripts to measure real numbers instead of guessing them.

## Offline eval suite — `offline_eval.py` (no keys, runs in CI)

66 labelled cases over the deterministic parts of the `/chat` pipeline,
gated by `tests/test_offline_eval.py` on every push (GitHub Actions):

| Check | Cases | What it measures |
|---|---|---|
| Language identification | 24 messages, 12 languages | script-aware detection, incl. one-word greetings and Hindi vs Marathi |
| Intent routing | 22 queries | keyword-router accuracy and coverage; unmatched messages must defer to the LLM classifier |
| Scheme retrieval | 20 paraphrased questions | Hit@1, Hit@3, MRR over `data/schemes.txt` (embedding retriever, or the BM25 fallback) |

```bash
python eval/offline_eval.py
python -m pytest -q tests
```

Live testing and this suite surfaced three bugs, since fixed: "hello" detected as
Finnish, plural keywords ("pests") missing the router, and short Hindi
questions tagged as Marathi.

## RAG grounding accuracy — `rag_eval.py`

A 12-question set against `/get-scheme-info` and `/get-agriculture-info`,
each with a known fact that must appear in a correct answer (a subsidy %,
an interest rate, a scheme name, etc.). Checks whether the generated answer
contains at least one of the expected keywords/phrases.

```bash
python eval/rag_eval.py            # keyword grounding check
python eval/rag_eval.py --judge    # + LLM-as-judge faithfulness and relevance
```

With `--judge`, GPT-OSS-120B (a larger model than the 20B generator) splits
each schemes answer into claims and checks every claim against the retrieved
contexts the endpoint now returns, reporting the share of supported claims.

**Result (2026-09-11, 12 questions):** 12/12 = 100% grounding accuracy,
9.2s average response latency (includes the Groq LLM call + retrieval).

**Result (2026-12-08, `--judge`):** 12/12 grounding, 7.4s average latency;
faithfulness 28/31 claims supported (90.3%), 6/8 scheme answers fully grounded,
8/8 relevant. The unsupported claims were how-to steps for e-NAM and a remark
on Soil Health Cards that the model added beyond the retrieved text.

This is a small sample — good enough to demonstrate the eval methodology
and catch regressions, not a statistically rigorous benchmark. Extend
`CASES` in the script with more Q&A pairs for a stronger number.

## Load test — `load_test.py`

Async concurrent load test against any endpoint, reporting throughput and
P50/P95/P99 latency.

```bash
python eval/load_test.py --endpoint /health --method GET --concurrency 50 --total 500
python eval/load_test.py --endpoint /detect-language --method POST \
    --payload '{"text": "hello"}' --concurrency 20 --total 200
python eval/load_test.py --endpoint /chat --method POST \
    --payload '{"message": "hello"}' --concurrency 5 --total 20
```

**Results (2026-09-11, single-process `uvicorn --reload` dev server, local machine):**

| Endpoint | Concurrency | Total | Success | Throughput | P50 | P95 |
|---|---|---|---|---|---|---|
| `GET /health` | 50 | 500 | 100% | 167 req/s | 280 ms | 348 ms |
| `POST /detect-language` | 20 | 200 | 100% | 275 req/s | 37 ms | 356 ms |
| `POST /chat` (full pipeline: LLM + translation + TTS) | 5 | 20 | 100% | 0.6 req/s | 8.2 s | 9.4 s |

Notes:
- These are dev-server numbers on a single machine/process — a production
  deployment (multiple `uvicorn` workers behind a load balancer, or serving
  from a paid/higher-tier LLM API) would improve on this, especially for
  `/chat`, but this repo has not been tested that way.
- `/chat` concurrency was kept modest deliberately: the Groq free tier has
  real rate limits, so pushing higher concurrency here mostly tests Groq's
  rate limiter, not this app's own performance.
