"""
Offline evaluation suite: no API keys, no running server, a few seconds.

Covers the deterministic parts of the /chat pipeline so regressions are caught
in CI before any LLM call:

  1. Language identification accuracy on labelled farmer messages
     (English, 8 Indian languages, very short greetings).
  2. Intent routing: accuracy and coverage of the keyword router; messages it
     does not match are deferred to the LLM classifier and reported apart.
  3. Retrieval quality of the schemes knowledge base: Hit@1, Hit@3 and MRR
     over paraphrased golden questions (no words copied from the titles
     where avoidable). Uses the embedding retriever when available, otherwise
     the BM25 keyword fallback, and says which one it measured.

Usage:
    python eval/offline_eval.py            # prints the report
    python eval/offline_eval.py --json     # machine-readable summary
The thresholds in THRESHOLDS are enforced by tests/test_offline_eval.py.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from app.services.intent_service import _keyword_match  # noqa: E402
from app.services.language_service import detect_language  # noqa: E402
from app.services.rag_service import keyword_search  # noqa: E402
from app.services.schemes_service import _load_chunks  # noqa: E402

THRESHOLDS = {"language_accuracy": 0.95, "intent_accuracy_on_matched": 0.95,
              "retrieval_hit_at_3": 0.90}

LANGUAGE_CASES = [
    ("hello", "en"), ("hi", "en"), ("thanks", "en"), ("ok", "en"),
    ("What is PM-KISAN scheme?", "en"),
    ("Will it rain in Nagpur tomorrow?", "en"),
    ("onion price in Nashik", "en"),
    ("how to stop whitefly on tomato", "en"),
    ("नमस्ते", "hi"),
    ("गेहूं का भाव क्या है?", "hi"),
    ("कल बारिश होगी क्या?", "hi"),
    ("प्रधानमंत्री किसान योजना में कितना पैसा मिलता है?", "hi"),
    ("कांद्याचा भाव काय आहे", "mr"),
    ("उद्या पाऊस पडेल का?", "mr"),
    ("வணக்கம்", "ta"),
    ("நாளை மழை பெய்யுமா?", "ta"),
    ("రేపు వర్షం పడుతుందా?", "te"),
    ("ಟೊಮೆಟೊ ಬೆಲೆ ಎಷ್ಟು?", "kn"),
    ("আজ ধানের দাম কত?", "bn"),
    ("ઘઉંનો ભાવ શું છે?", "gu"),
    ("ਕਣਕ ਦਾ ਭਾਅ ਕੀ ਹੈ?", "pa"),
    ("നാളെ മഴ പെയ്യുമോ?", "ml"),
    ("ଆଜି ଧାନ ଦର କେତେ?", "or"),
    ("گندم کی قیمت کیا ہے؟", "ur"),
]

INTENT_CASES = [
    ("Will it rain in Pune tomorrow?", "weather"),
    ("What is the temperature in Ludhiana?", "weather"),
    ("weather forecast for Nashik this week", "weather"),
    ("Is humidity high in Guntur today?", "weather"),
    ("What is the onion price in Nashik mandi?", "mandi_price"),
    ("current market rate of wheat in Punjab", "mandi_price"),
    ("Where can I sell my soybean at a good rate?", "mandi_price"),
    ("cotton price per quintal in Rajkot", "mandi_price"),
    ("What is the PM-KISAN scheme?", "scheme_info"),
    ("Is there a subsidy for drip irrigation?", "scheme_info"),
    ("How do I get a Kisan Credit Card?", "scheme_info"),
    ("Tell me about Fasal Bima Yojana", "scheme_info"),
    ("How to control pests in cotton?", "crop_care"),
    ("My tomato leaves are curling, what disease is it?", "crop_care"),
    ("Which fertilizer is best for paddy?", "crop_care"),
    ("When is the right time for sowing wheat?", "crop_care"),
    ("hello", "greeting"),
    ("Namaste", "greeting"),
    ("good morning", "greeting"),
    ("hey there", "greeting"),
    # No keyword: these must fall through to the LLM classifier.
    ("Who are you?", None),
    ("Can you help my family farm earn more?", None),
]

RETRIEVAL_CASES = [
    ("How much yearly income support does the central government pay small farmers?", "PM-KISAN"),
    ("Is there direct cash transfer to farmer bank accounts every four months?", "PM-KISAN"),
    ("My crop was destroyed by hailstorm, which insurance covers it?", "PMFBY"),
    ("What premium does a farmer pay to insure kharif crops?", "PMFBY"),
    ("How can I get a short-term loan for seeds at low interest?", "Kisan Credit Card"),
    ("Which card gives farmers credit at 4 percent interest?", "Kisan Credit Card"),
    ("Is there financial help to install a drip system on my farm?", "PMKSY"),
    ("subsidy for sprinkler micro-irrigation for marginal farmers", "PMKSY"),
    ("How do I find out which nutrients my soil is missing?", "Soil Health Card"),
    ("Government test of soil with fertilizer recommendation for my field", "Soil Health Card"),
    ("Which mission supports climate-resilient sustainable farming practices?", "NMSA"),
    ("programme for water use efficiency and integrated farming systems", "NMSA"),
    ("Which scheme gives states flexible funds for agriculture development?", "RKVY"),
    ("central assistance to states to plan their own farm projects", "RKVY"),
    ("Can I sell my produce online to buyers in other states?", "e-NAM"),
    ("electronic trading portal linking APMC mandis", "e-NAM"),
    ("Is there money for converting my farm to organic cultivation?", "PKVY"),
    ("cluster-based organic farming assistance per hectare", "PKVY"),
    ("loan with interest subvention for building a cold storage warehouse", "AIF"),
    ("financing for post-harvest infrastructure like processing units", "AIF"),
]


def eval_language() -> dict:
    wrong = [(t, exp, got) for t, exp in LANGUAGE_CASES if (got := detect_language(t)) != exp]
    acc = 1 - len(wrong) / len(LANGUAGE_CASES)
    return {"language_accuracy": acc, "language_n": len(LANGUAGE_CASES), "language_errors": wrong}


def eval_intent() -> dict:
    matched = [(t, exp, _keyword_match(t)) for t, exp in INTENT_CASES if exp is not None]
    correct = sum(got == exp for _, exp, got in matched)
    covered = [m for m in matched if m[2] is not None]
    deferred_ok = sum(_keyword_match(t) is None for t, exp in INTENT_CASES if exp is None)
    errors = [(t, exp, got) for t, exp, got in matched if got != exp]
    return {
        "intent_accuracy_on_matched": correct / len(matched),
        "intent_keyword_coverage": len(covered) / len(matched),
        "intent_n": len(matched),
        "intent_deferred_to_llm": f"{deferred_ok}/{sum(e is None for _, e in INTENT_CASES)}",
        "intent_errors": errors,
    }


def _retriever():
    """Embedding search over a FAISS index when an embedder is available."""
    chunks = _load_chunks()
    try:
        from app.services.rag_service import embed
        import numpy as np
        vectors = embed(chunks)

        def search(q, k):
            scores = vectors @ embed([q])[0]
            return [chunks[i] for i in np.argsort(-scores)[:k]]
        return "embedding (all-MiniLM-L6-v2)", search
    except Exception:  # noqa: BLE001
        return "BM25 keyword fallback", lambda q, k: keyword_search(q, chunks, k)


def eval_retrieval(k: int = 3) -> dict:
    name, search = _retriever()
    hits1 = hits3 = 0
    rr = []
    misses = []
    for query, expected in RETRIEVAL_CASES:
        results = search(query, k)
        rank = next((i + 1 for i, c in enumerate(results) if expected.lower() in c.split("\n")[0].lower()), None)
        hits1 += rank == 1
        hits3 += rank is not None
        rr.append(1 / rank if rank else 0)
        if rank is None:
            misses.append((query, expected))
    n = len(RETRIEVAL_CASES)
    return {"retriever": name, "retrieval_n": n, "retrieval_hit_at_1": hits1 / n,
            "retrieval_hit_at_3": hits3 / n, "retrieval_mrr": sum(rr) / n, "retrieval_misses": misses}


def run_all() -> dict:
    summary = {}
    summary.update(eval_language())
    summary.update(eval_intent())
    summary.update(eval_retrieval())
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    s = run_all()
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return
    print(f"Language ID accuracy : {s['language_accuracy']:.0%} (n={s['language_n']}, {len({l for _, l in LANGUAGE_CASES})} languages)")
    for t, exp, got in s["language_errors"]:
        print(f"   wrong: {t!r} expected {exp}, got {got}")
    print(f"Intent routing       : {s['intent_accuracy_on_matched']:.0%} accuracy, "
          f"{s['intent_keyword_coverage']:.0%} keyword coverage (n={s['intent_n']}); "
          f"no-keyword messages deferred to LLM: {s['intent_deferred_to_llm']}")
    for t, exp, got in s["intent_errors"]:
        print(f"   wrong: {t!r} expected {exp}, got {got}")
    print(f"Retrieval ({s['retriever']}): Hit@1 {s['retrieval_hit_at_1']:.0%}, "
          f"Hit@3 {s['retrieval_hit_at_3']:.0%}, MRR {s['retrieval_mrr']:.2f} (n={s['retrieval_n']})")
    for q, exp in s["retrieval_misses"]:
        print(f"   miss: {q!r} (expected {exp})")


if __name__ == "__main__":
    main()
