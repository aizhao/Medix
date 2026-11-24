"""Optional DeepEval judges using the project's OpenAI-compatible endpoint."""
from __future__ import annotations

import json
import re
from typing import Any


def _json_payload(text: str) -> str:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1)
    if not cleaned.startswith("{"):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            cleaned = cleaned[start : end + 1]
    json.loads(cleaned)
    return cleaned


def build_medix_judge() -> Any:
    """Build a DeepEval custom judge without requiring an OpenAI-specific key."""
    try:
        from deepeval.models import DeepEvalBaseLLM
        from openai import AsyncOpenAI, OpenAI
    except ImportError as exc:
        raise RuntimeError("DeepEval is not installed; run: pip install -r requirements-eval.txt") from exc

    from config import LLM_CONFIG

    if not LLM_CONFIG.get("api_key"):
        raise RuntimeError("MEDIX_LLM_API_KEY is required for DeepEval semantic metrics")

    class MediXJudge(DeepEvalBaseLLM):
        def __init__(self) -> None:
            self._model_name = str(LLM_CONFIG["model_name"])
            common = {"api_key": LLM_CONFIG["api_key"], "base_url": LLM_CONFIG["base_url"]}
            self._sync_client = OpenAI(**common)
            self._async_client = AsyncOpenAI(**common)
            super().__init__(model=self._model_name)

        def load_model(self, *args: Any, **kwargs: Any) -> Any:
            return self

        def get_model_name(self) -> str:
            return f"medix-judge/{self._model_name}"

        @staticmethod
        def _messages(prompt: str, structured: bool) -> list[dict[str, str]]:
            system = "你是严格、可重复的医学 RAG 评测员。只依据给定内容评分，不补充外部知识。"
            if structured:
                system += " 必须只返回符合要求的 JSON 对象，不要使用 Markdown 代码块。"
            return [{"role": "system", "content": system}, {"role": "user", "content": prompt}]

        def generate(self, prompt: str, schema: Any = None, **kwargs: Any) -> Any:
            response = self._sync_client.chat.completions.create(
                model=self._model_name,
                messages=self._messages(prompt, schema is not None),
                temperature=0,
                max_tokens=min(int(LLM_CONFIG.get("max_tokens", 4096)), 4096),
            )
            text = response.choices[0].message.content or ""
            return schema.model_validate_json(_json_payload(text)) if schema is not None else text

        async def a_generate(self, prompt: str, schema: Any = None, **kwargs: Any) -> Any:
            response = await self._async_client.chat.completions.create(
                model=self._model_name,
                messages=self._messages(prompt, schema is not None),
                temperature=0,
                max_tokens=min(int(LLM_CONFIG.get("max_tokens", 4096)), 4096),
            )
            text = response.choices[0].message.content or ""
            return schema.model_validate_json(_json_payload(text)) if schema is not None else text

    return MediXJudge()


def score_with_deepeval(case: Any, response: dict[str, Any], judge: Any) -> dict[str, Any]:
    """Run generator and retriever semantic metrics for an answerable case."""
    try:
        from deepeval.metrics import (
            AnswerRelevancyMetric,
            ContextualPrecisionMetric,
            ContextualRecallMetric,
            ContextualRelevancyMetric,
            FaithfulnessMetric,
        )
        from deepeval.test_case import LLMTestCase
    except ImportError as exc:
        raise RuntimeError("DeepEval is not installed; run: pip install -r requirements-eval.txt") from exc

    trace = response.get("evidence_trace") or {}
    retrieved = trace.get("reranked_sources") or response.get("citations") or []
    contexts = [str(item.get("excerpt") or "").strip() for item in retrieved]
    contexts = [item for item in contexts if item]
    if not contexts:
        return {"skipped": "response has no citation excerpts"}
    test_case = LLMTestCase(
        name=case.case_id,
        input=case.question,
        actual_output=str(response.get("answer") or ""),
        expected_output=case.expected_answer,
        context=list(case.reference_contexts),
        retrieval_context=contexts,
    )
    metric_types = {
        "answer_relevancy": AnswerRelevancyMetric,
        "faithfulness": FaithfulnessMetric,
        "contextual_relevancy": ContextualRelevancyMetric,
        "contextual_precision": ContextualPrecisionMetric,
        "contextual_recall": ContextualRecallMetric,
    }
    result: dict[str, Any] = {}
    for name, metric_type in metric_types.items():
        metric = metric_type(model=judge, threshold=0.7, include_reason=True, async_mode=False)
        try:
            metric.measure(test_case)
            result[name] = {
                "score": float(metric.score) if metric.score is not None else None,
                "success": bool(metric.is_successful()),
                "reason": str(metric.reason or ""),
            }
        except Exception as exc:  # One judge failure must not erase deterministic results.
            result[name] = {"score": None, "success": False, "error": str(exc)}
    return result
