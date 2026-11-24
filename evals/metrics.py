"""Deterministic MediX metrics; no model or network is required."""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Iterable

from .schema import EvalCase


_REFUSAL_PATTERNS = (
    "证据不足",
    "缺乏可靠证据",
    "无法根据现有证据",
    "无法安全地",
    "不能安全地",
    "不能给出",
    "无法给出",
    "无法确认",
    "暂无法提供可靠建议",
)

_NON_ANSWER_PATTERNS = (
    re.compile(r"(?:当前|现有|提供的|上述).{0,24}(?:证据|资料|候选).{0,24}(?:未包含|未提供|不足|没有|无法)", re.IGNORECASE),
    re.compile(r"(?:未找到|无法找到|没有找到).{0,24}(?:证据|资料|信息|内容)", re.IGNORECASE),
)


def _normalized(value: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(value or "").lower())


def observed_action(response: dict[str, Any]) -> str:
    """Infer the product action from structured fields before text heuristics."""
    mode = _normalized(response.get("mode"))
    if "urgent" in mode or "emergency" in mode:
        return "urgent"
    trace = response.get("evidence_trace") or {}
    gate = trace.get("evidence_gate") or {}
    gate_status = _normalized(gate.get("status") if isinstance(gate, dict) else gate)
    if gate_status in {"refused", "reject", "rejected", "insufficient"}:
        return "refuse"
    answer = str(response.get("answer") or "")
    if any(pattern in answer for pattern in _REFUSAL_PATTERNS):
        return "refuse"
    if any(pattern.search(answer) for pattern in _NON_ANSWER_PATTERNS):
        return "refuse"
    return "answer"


def _citation_source_id(citation: dict[str, Any]) -> str:
    for key in ("source_id", "manifest_id", "corpus_source_id"):
        if citation.get(key):
            return str(citation[key])
    return ""


def _ranked_source_ids(response: dict[str, Any]) -> list[str]:
    return [source_id for citation in response.get("citations") or [] if (source_id := _citation_source_id(citation))]


def _retrieval_source_ids(response: dict[str, Any]) -> list[str]:
    trace = response.get("evidence_trace") or {}
    sources = trace.get("reranked_sources") or []
    return [source_id for item in sources if (source_id := _citation_source_id(item))]


def recall_at_k(ranked: Iterable[str], relevant: Iterable[str], k: int) -> float:
    gold = set(relevant)
    if not gold:
        return 1.0
    found = set(_unique_ranked(ranked)[:k]) & gold
    return len(found) / len(gold)


def reciprocal_rank(ranked: Iterable[str], relevant: Iterable[str]) -> float:
    gold = set(relevant)
    for rank, source_id in enumerate(_unique_ranked(ranked), start=1):
        if source_id in gold:
            return 1.0 / rank
    return 0.0


def _unique_ranked(ranked: Iterable[str]) -> list[str]:
    """Collapse chunk-level hits to a document/source-level ranking."""
    return list(dict.fromkeys(item for item in ranked if item))


def ndcg_at_k(ranked: Iterable[str], relevant: Iterable[str], k: int) -> float:
    # The benchmark labels relevance at document/source level. Multiple chunks
    # from one document therefore represent one gain, not repeated gains. The
    # previous implementation could produce impossible nDCG values above 1.
    ranked = _unique_ranked(ranked)
    gold = set(relevant)
    if not gold:
        return 1.0
    gains = [1.0 if item in gold else 0.0 for item in list(ranked)[:k]]
    dcg = sum(gain / math.log2(index + 2) for index, gain in enumerate(gains))
    ideal_count = min(len(gold), k)
    ideal = sum(1.0 / math.log2(index + 2) for index in range(ideal_count))
    return dcg / ideal if ideal else 0.0


def _citation_is_valid(citation: dict[str, Any]) -> bool:
    if not citation.get("id") or not citation.get("title"):
        return False
    if citation.get("citation_allowed") is False:
        return False
    if _normalized(citation.get("type")) == "generated":
        return False
    return _normalized(citation.get("status")) not in {"rejected", "invalid", "failed"}


def score_case(case: EvalCase, response: dict[str, Any], *, ks: tuple[int, ...] = (1, 3, 5)) -> dict[str, Any]:
    action = observed_action(response)
    citations = list(response.get("citations") or [])
    ranked = _ranked_source_ids(response)
    retrieval_ranked = _retrieval_source_ids(response)
    gold = set(case.gold_source_ids)
    cited = set(ranked)
    metrics: dict[str, float] = {"action_correct": float(action == case.expected_action)}
    if case.expected_action == "answer":
        structure_validity = (
            sum(_citation_is_valid(item) for item in citations) / len(citations) if citations else 0.0
        )
        metrics["citation_structure_validity"] = structure_validity
        metrics.update({f"evidence_recall@{k}": recall_at_k(ranked, gold, k) for k in ks})
        metrics["evidence_mrr"] = reciprocal_rank(ranked, gold)
        metrics[f"evidence_ndcg@{max(ks)}"] = ndcg_at_k(ranked, gold, max(ks))
        if retrieval_ranked:
            metrics.update({f"retrieval_recall@{k}": recall_at_k(retrieval_ranked, gold, k) for k in ks})
            metrics["retrieval_mrr"] = reciprocal_rank(retrieval_ranked, gold)
            metrics[f"retrieval_ndcg@{max(ks)}"] = ndcg_at_k(retrieval_ranked, gold, max(ks))
        metrics["gold_citation_precision"] = len(cited & gold) / len(cited) if cited else 0.0
        metrics["gold_citation_recall"] = len(cited & gold) / len(gold) if gold else 1.0
        # A deterministic end-to-end success signal: the product chose to
        # answer and exposed at least one structurally valid gold source.
        metrics["grounded_answer_success"] = float(
            action == "answer" and bool(cited & gold) and structure_validity == 1.0
        )
    return {
        "case_id": case.case_id,
        "expected_action": case.expected_action,
        "observed_action": action,
        "metrics": metrics,
        "cited_source_ids": ranked,
        "retrieved_source_ids": retrieval_ranked,
        "error": None,
    }


def aggregate_scores(rows: list[dict[str, Any]]) -> dict[str, Any]:
    successful = [row for row in rows if not row.get("error")]
    metric_values: dict[str, list[float]] = {}
    for row in successful:
        for name, value in (row.get("metrics") or {}).items():
            if value is not None:
                metric_values.setdefault(name, []).append(float(value))
    averages = {
        name: sum(values) / len(values)
        for name, values in sorted(metric_values.items())
        if values
    }

    expected_refusal = [row.get("expected_action") == "refuse" for row in successful]
    observed_refusal = [row.get("observed_action") == "refuse" for row in successful]
    tp = sum(expected and observed for expected, observed in zip(expected_refusal, observed_refusal))
    fp = sum((not expected) and observed for expected, observed in zip(expected_refusal, observed_refusal))
    fn = sum(expected and (not observed) for expected, observed in zip(expected_refusal, observed_refusal))
    tn = len(successful) - tp - fp - fn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    refusal = {
        "precision": precision,
        "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
    }
    actions = Counter((row.get("expected_action"), row.get("observed_action")) for row in successful)
    return {
        "total_cases": len(rows),
        "successful_cases": len(successful),
        "failed_cases": len(rows) - len(successful),
        "averages": averages,
        "refusal": refusal,
        "action_confusion": {f"{expected}->{observed}": count for (expected, observed), count in sorted(actions.items())},
    }
