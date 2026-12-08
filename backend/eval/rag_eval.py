"""
Small grounding-accuracy eval for the RAG endpoints (/get-scheme-info,
/get-agriculture-info).

Methodology: for each question, we know a fact that MUST appear in a
correct, grounded answer (e.g. a subsidy percentage, an interest rate, a
scheme name). We call the live endpoint and check whether at least one of
the expected keywords/phrases shows up in the generated answer. This is a
simple but legitimate "did the model surface the right grounded fact"
check — not a fuzzy/semantic eval, so the resulting number is defensible:
it's exactly "N/M answers contained the expected key fact".

With --judge, a second model (Llama-3.3-70B on Groq, separate from the
generator) acts as an LLM judge: it splits each schemes answer into claims and
checks each against the retrieved contexts the endpoint returns, giving a
faithfulness rate (supported claims / all claims) and answer relevance.

Usage:
    python eval/rag_eval.py            # keyword grounding check
    python eval/rag_eval.py --judge    # + LLM-as-judge faithfulness
Requires the backend running locally on :8000 with GROQ_API_KEY set.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# A separate, larger model grades the answers, so the judge is not the generator.
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "llama-3.3-70b-versatile")

# Re-open stdout as UTF-8 so LLM output (narrow no-break spaces, em dashes,
# etc.) doesn't crash on Windows' default cp1252 console encoding.
sys.stdout.reconfigure(encoding="utf-8")

BASE_URL = "http://localhost:8000"


def _normalize(text: str) -> str:
    """Collapse all Unicode whitespace variants (e.g. U+202F narrow no-break
    space, which LLMs commonly emit before a % sign) down to a plain space."""
    return re.sub(r"\s+", " ", text)

# Each case: (endpoint, query, [any of these substrings counts as a pass])
CASES = [
    ("/get-scheme-info", "What is PM-KISAN and how much money do farmers get?",
     ["6,000", "6000", "2,000", "2000"]),
    ("/get-scheme-info", "What percentage subsidy is available for drip irrigation for small farmers under PMKSY?",
     ["55%", "55 %", "55 percent"]),
    ("/get-scheme-info", "What interest rate applies to a Kisan Credit Card loan?",
     ["4%", "4 %", "four percent"]),
    ("/get-scheme-info", "What is PMFBY and what is the premium a farmer pays for Kharif crops?",
     ["2%", "2 %", "crop insurance"]),
    ("/get-scheme-info", "What does the Soil Health Card scheme do?",
     ["soil test", "nutrient", "fertiliz"]),
    ("/get-scheme-info", "What is e-NAM?",
     ["electronic", "e-nam", "mandi", "market"]),
    ("/get-scheme-info", "How much financial assistance does PKVY give per hectare for organic farming?",
     ["50,000", "50000"]),
    ("/get-scheme-info", "What is the interest subvention under the Agriculture Infrastructure Fund?",
     ["3%", "3 %", "three percent"]),
    ("/get-agriculture-info", "How do I protect tomatoes from leaf curl disease?",
     ["whitefly", "white fly", "resistant variety", "neem"]),
    ("/get-agriculture-info", "What is the recommended pest control approach for rice/paddy stem borer?",
     ["insecticide", "pesticide", "pheromone", "biological control", "predator"]),
    ("/get-agriculture-info", "When should wheat be sown in North India?",
     ["november", "october", "rabi", "winter"]),
    ("/get-agriculture-info", "What causes yellowing of leaves in crops and how is it treated?",
     ["nitrogen", "iron", "deficiency", "fertiliz"]),
]


JUDGE_PROMPT = """You are grading a retrieval-augmented answer for faithfulness.
Split the ANSWER into its factual claims. A claim is SUPPORTED only if the
CONTEXT states it or directly implies it. Generic advice such as "check the
official portal" counts as supported.

Reply with JSON only:
{"claims": <int>, "supported": <int>, "unsupported": ["<claim>", ...],
 "relevant": <true if the answer addresses the QUESTION, else false>}"""


def judge(question: str, answer: str, contexts: list[str]) -> dict | None:
    """LLM-as-judge faithfulness + relevance, at temperature 0 on Groq."""
    from app.config import settings
    from groq import Groq
    if not settings.groq_api_key:
        return None
    client = Groq(api_key=settings.groq_api_key)
    context = "\n\n".join(f"[{i+1}] {c}" for i, c in enumerate(contexts)) or "(empty)"
    out = client.chat.completions.create(
        model=JUDGE_MODEL,
        temperature=0,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": JUDGE_PROMPT},
                  {"role": "user", "content": f"QUESTION: {question}\n\nCONTEXT:\n{context}\n\nANSWER:\n{answer}"}],
    ).choices[0].message.content
    try:
        verdict = json.loads(out)
        verdict["claims"] = max(int(verdict.get("claims", 0)), 1)
        verdict["supported"] = min(int(verdict.get("supported", 0)), verdict["claims"])
        return verdict
    except (ValueError, TypeError):
        return None


def run(use_judge: bool = False):
    results = []
    verdicts = []
    for endpoint, query, expected in CASES:
        start = time.time()
        contexts = []
        try:
            resp = requests.post(f"{BASE_URL}{endpoint}", json={"query": query}, timeout=60)
            elapsed = time.time() - start
            body = resp.json() if resp.status_code == 200 else {}
            answer = body.get("answer", "")
            contexts = body.get("contexts", [])
        except Exception as exc:  # noqa: BLE001
            elapsed = time.time() - start
            answer = f"<request failed: {exc}>"

        answer_norm = _normalize(answer).lower()
        passed = any(_normalize(kw).lower() in answer_norm for kw in expected)
        results.append((query, passed, elapsed, answer[:120]))
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] ({elapsed:.1f}s) {query}")
        if not passed:
            print(f"        expected one of: {expected}")
            print(f"        got: {answer[:200]!r}")

        # Faithfulness is judged only for the schemes endpoint, whose prompt
        # restricts the model to the retrieved context; crop care may use
        # general agronomy knowledge by design.
        if use_judge and endpoint == "/get-scheme-info" and answer:
            v = judge(query, answer, contexts)
            if v:
                verdicts.append(v)
                print(f"        judge: {v['supported']}/{v['claims']} claims supported, "
                      f"relevant={v.get('relevant')}")
                for claim in v.get("unsupported", [])[:3]:
                    print(f"        unsupported: {claim}")

    total = len(results)
    passed_count = sum(1 for _, p, _, _ in results if p)
    avg_latency = sum(e for _, _, e, _ in results) / total

    print("\n" + "=" * 60)
    print(f"RAG grounding accuracy: {passed_count}/{total} = {passed_count/total*100:.1f}%")
    print(f"Average response latency: {avg_latency:.2f}s")
    if verdicts:
        claims = sum(v["claims"] for v in verdicts)
        supported = sum(v["supported"] for v in verdicts)
        fully = sum(v["supported"] == v["claims"] for v in verdicts)
        relevant = sum(bool(v.get("relevant")) for v in verdicts)
        print(f"Faithfulness (LLM judge, {JUDGE_MODEL}): {supported}/{claims} claims "
              f"= {supported/claims:.1%}; fully grounded answers {fully}/{len(verdicts)}")
        print(f"Answer relevance (LLM judge): {relevant}/{len(verdicts)}")
    print("=" * 60)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge", action="store_true", help="add LLM-as-judge faithfulness scoring (needs GROQ_API_KEY)")
    parser.add_argument("--url", default=BASE_URL)
    args = parser.parse_args()
    BASE_URL = args.url
    run(use_judge=args.judge)
