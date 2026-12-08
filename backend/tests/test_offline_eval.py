"""Regression gate: the offline eval suite must stay above its thresholds."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))

import offline_eval  # noqa: E402


def test_language_identification():
    r = offline_eval.eval_language()
    assert r["language_accuracy"] >= offline_eval.THRESHOLDS["language_accuracy"], r["language_errors"]


def test_intent_routing():
    r = offline_eval.eval_intent()
    assert r["intent_accuracy_on_matched"] >= offline_eval.THRESHOLDS["intent_accuracy_on_matched"], r["intent_errors"]


def test_scheme_retrieval():
    r = offline_eval.eval_retrieval()
    assert r["retrieval_hit_at_3"] >= offline_eval.THRESHOLDS["retrieval_hit_at_3"], r["retrieval_misses"]
