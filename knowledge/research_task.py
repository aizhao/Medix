"""Research task template: PICO -> retrieval DAG -> autonomous retrieval agent.

The template is deterministic about the shape of the plan (so budgets, events
and checkpoints stay predictable) while the PICO step and the retrieval agent
are LLM-driven. Steps:

    pico -> pubmed -\
                    -> retrieval -> synthesis
           kb --------/

- ``pico``: strong model extracts PICO fields and search queries;
- ``pubmed`` / ``kb``: parallel seed retrieval (PubMed metadata+abstracts, KB);
- ``retrieval``: fast-model ReAct subagent fills evidence gaps with tools;
- ``synthesis``: EvidenceSynthesizer writes a structured report (conflicts
  included), EvidenceGate verifies claim-level citations before release.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from loguru import logger

from agents.runtime.planner import TaskPlan, TaskStep, _extract_json
from config import LLM_MODELS
from core.llm_client import LLMClient
from knowledge.evidence_synthesizer import EvidenceSynthesizer
from knowledge.pubmed import PubMedArticle, PubMedClient, PubMedError
from knowledge.research_evidence import (
    build_evidence,
    chunk_text,
    citations_from,
    compose_final_answer,
    gate_summary,
)
from knowledge.trusted_qa import EvidenceGate

RESEARCH_STEP_IDS = ("pico", "pubmed", "kb", "retrieval", "synthesis")
RETRIEVAL_TOOL_WHITELIST = ["pubmed_search", "search_knowledge", "clinical_guideline"]
DEFAULT_KB_TYPES = ["clinical_guideline", "drug_label", "textbook", "research", "standard"]

_PICO_PROMPT = """你是循证医学研究员。把用户问题拆解为 PICO 结构并生成检索式，只输出 JSON，不要输出其他文字。

输出格式：
{{
  "population": "人群/疾病",
  "intervention": "干预/暴露",
  "comparison": "对照（可为空）",
  "outcome": "结局指标",
  "question": "规范化后的研究问题",
  "key_terms": ["英文检索关键词"],
  "pubmed_queries": ["1-3 条 PubMed 检索式，英文，可用 AND/OR"],
  "kb_queries": ["1-3 条中文知识库检索式"]
}}

用户问题：{question}
"""


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


class ResearchTemplate:
    def __init__(
        self,
        llm_client: Optional[Any] = None,
        strong_llm: Optional[Any] = None,
        fast_llm: Optional[Any] = None,
        pubmed_client: Optional[Any] = None,
        knowledge_base: Optional[Any] = None,
        retrieval_tools: Optional[List[str]] = None,
        retrieval_tool_cap: Optional[int] = None,
        retrieval_iterations: int = 3,
        retrieval_agent_factory: Optional[Any] = None,
        synthesizer: Optional[Any] = None,
        evidence_gate: Optional[Any] = None,
        model_config: Optional[Dict[str, Any]] = None,
    ):
        self.model_config = model_config
        self._models = (model_config or {}).get("models") or LLM_MODELS
        self.strong_llm = strong_llm or llm_client or LLMClient(model_name=self._models["strong"], config=model_config)
        self.fast_llm = fast_llm or llm_client or LLMClient(model_name=self._models["fast"], config=model_config)
        self._fast_client: Optional[Any] = self.fast_llm
        self._pubmed = pubmed_client
        self._kb = knowledge_base
        self.retrieval_tools = list(retrieval_tools or RETRIEVAL_TOOL_WHITELIST)
        self.retrieval_tool_cap = retrieval_tool_cap or _env_int("MEDIX_RESEARCH_RETRIEVAL_TOOLS", 6)
        self.retrieval_iterations = max(1, int(retrieval_iterations))
        self.retrieval_agent_factory = retrieval_agent_factory
        self.synthesizer = synthesizer or EvidenceSynthesizer(llm_client=self.strong_llm)
        self.gate = evidence_gate or EvidenceGate(self.strong_llm)

    # ---- plan -----------------------------------------------------------
    def build_plan(self, task: Dict[str, Any]) -> TaskPlan:
        return TaskPlan(
            task_id=str(task["id"]),
            goal=str(task["title"]),
            steps=[
                TaskStep(id="pico", task="PICO 解析与检索式生成"),
                TaskStep(id="pubmed", task="PubMed 文献检索", depends_on=["pico"]),
                TaskStep(id="kb", task="知识库证据检索", depends_on=["pico"]),
                TaskStep(id="retrieval", task="自主检索补全", depends_on=["pubmed", "kb"]),
                TaskStep(id="synthesis", task="证据综合与引用成稿", depends_on=["retrieval"]),
            ],
        )

    # ---- dispatch -------------------------------------------------------
    async def handle_step(
        self,
        step: TaskStep,
        inputs: Dict[str, Any],
        *,
        question: str,
        task_id: str = "",
        budget_remaining: int,
        notes: Optional[List[str]] = None,
        token_sink=None,
        event_sink=None,
        owner_id: str = "",
        collection_id: str = "",
    ) -> Dict[str, Any]:
        notes = [str(note).strip() for note in (notes or []) if str(note).strip()]
        if notes:
            question = question + "\n\n用户补充说明：\n" + "\n".join(f"- {note}" for note in notes)
        from knowledge.milvus_kb import knowledge_scope

        with knowledge_scope(owner_id=owner_id, corpus_id=collection_id):
            if step.id == "pico":
                return await self._pico(question, event_sink)
            if step.id == "pubmed":
                return await self._pubmed_step(inputs.get("pico") or {}, budget_remaining, event_sink)
            if step.id == "kb":
                return await self._kb_search(
                    inputs.get("pico") or {}, event_sink, owner_id=owner_id, collection_id=collection_id
                )
            if step.id == "retrieval":
                return await self._retrieval(question, inputs, budget_remaining, event_sink)
            if step.id == "synthesis":
                return await self._synthesis(question, inputs, token_sink, event_sink)
        raise ValueError(f"未知研究步骤: {step.id}")

    # ---- pico -----------------------------------------------------------
    async def _pico(self, question: str, event_sink) -> Dict[str, Any]:
        raw = await self.strong_llm.chat([
            {"role": "user", "content": _PICO_PROMPT.format(question=question)}
        ], temperature=0.2)
        data = _extract_json(raw) or {}
        pico = {
            "population": str(data.get("population") or ""),
            "intervention": str(data.get("intervention") or ""),
            "comparison": str(data.get("comparison") or ""),
            "outcome": str(data.get("outcome") or ""),
            "question": str(data.get("question") or question),
            "key_terms": [str(v) for v in data.get("key_terms") or []],
            "pubmed_queries": [str(v).strip() for v in data.get("pubmed_queries") or [] if str(v).strip()],
            "kb_queries": [str(v).strip() for v in data.get("kb_queries") or [] if str(v).strip()],
        }
        if not pico["pubmed_queries"]:
            pico["pubmed_queries"] = [pico["question"] or question]
        if not pico["kb_queries"]:
            pico["kb_queries"] = [question]
        if event_sink:
            await event_sink("pico", {
                "population": pico["population"],
                "intervention": pico["intervention"],
                "outcome": pico["outcome"],
                "pubmed_queries": pico["pubmed_queries"][:3],
            })
        return {"answer": pico["question"], "pico": pico, "tool_results": [], "warnings": []}

    # ---- pubmed ---------------------------------------------------------
    def _pubmed_client(self) -> Any:
        if self._pubmed is None:
            self._pubmed = PubMedClient()
        return self._pubmed

    async def _pubmed_step(self, pico_step: Dict[str, Any], budget_remaining: int, event_sink) -> Dict[str, Any]:
        pico = pico_step.get("pico") or {}
        queries = list(pico.get("pubmed_queries") or [])[:3]
        if not queries:
            return {"answer": "无 PubMed 检索式", "articles": [], "tool_results": [], "warnings": ["PICO 未生成 PubMed 检索式"]}
        allowed = max(0, min(len(queries), budget_remaining))
        articles: List[Dict[str, Any]] = []
        tool_results: List[Dict[str, Any]] = []
        warnings: List[str] = []
        for query in queries[:allowed]:
            try:
                rows: List[PubMedArticle] = await self._pubmed_client().search(query, max_results=3)
            except PubMedError as exc:
                warnings.append(f"PubMed 检索失败: {exc}")
                continue
            tool_results.append({
                "tool": "pubmed_search",
                "arguments": {"query": query},
                "result": {"articles": [article.to_dict() for article in rows]},
            })
            for article in rows:
                articles.append(article.to_dict())
        articles = _dedupe_articles(articles)
        if event_sink:
            await event_sink("pubmed", {"queries": queries[:allowed], "articles": len(articles)})
        return {
            "answer": f"PubMed 检索 {len(articles)} 篇文献",
            "articles": articles,
            "citations": [_article_citation(article) for article in articles],
            "tool_results": tool_results,
            "warnings": warnings,
        }

    # ---- knowledge base -------------------------------------------------
    def _knowledge_base(self) -> Any:
        if self._kb is None:
            from knowledge.deep_research_workflow import get_knowledge_base
            self._kb = get_knowledge_base()
        return self._kb

    async def _kb_search(
        self,
        pico_step: Dict[str, Any],
        event_sink,
        owner_id: str = "",
        collection_id: str = "",
    ) -> Dict[str, Any]:
        pico = pico_step.get("pico") or {}
        queries = list(pico.get("kb_queries") or [])[:2]
        docs: List[Dict[str, Any]] = []
        tool_results: List[Dict[str, Any]] = []
        warnings: List[str] = []
        if not queries:
            return {"answer": "无知识库检索式", "docs": [], "tool_results": [], "warnings": []}
        try:
            kb = self._knowledge_base()
            for query in queries:
                grouped = kb.search_by_sources(
                    query,
                    DEFAULT_KB_TYPES,
                    top_k_per_source=2,
                    corpus_id=collection_id or None,
                    owner_id=owner_id or None,
                )
                rows = [doc for group in grouped.values() for doc in group]
                tool_results.append({
                    "tool": "search_knowledge",
                    "arguments": {"query": query},
                    "result": {"documents": len(rows)},
                })
                docs.extend(rows)
        except Exception as exc:  # noqa: BLE001 - KB is optional and must not fail the task
            logger.warning(f"知识库检索不可用: {exc}")
            warnings.append(f"知识库检索不可用: {exc}")
        docs = _dedupe_docs(docs)
        if event_sink:
            await event_sink("kb", {"queries": queries, "documents": len(docs)})
        return {
            "answer": f"知识库检索 {len(docs)} 条",
            "docs": docs,
            "tool_results": tool_results,
            "warnings": warnings,
        }

    # ---- autonomous retrieval -------------------------------------------
    async def _retrieval(
        self,
        question: str,
        inputs: Dict[str, Any],
        budget_remaining: int,
        event_sink,
    ) -> Dict[str, Any]:
        pico_step = inputs.get("pico") or {}
        pico = pico_step.get("pico") or {}
        articles = list((inputs.get("pubmed") or {}).get("articles") or [])
        docs = list((inputs.get("kb") or {}).get("docs") or [])
        warnings: List[str] = []
        if budget_remaining <= 0:
            return {
                "answer": "检索预算耗尽，使用已有证据。",
                "articles": [], "citations": [], "tool_results": [],
                "warnings": ["检索预算耗尽，未执行自主补检索"],
            }
        max_calls = min(budget_remaining, self.retrieval_tool_cap)
        context = {
            "研究问题": question,
            "PICO": pico,
            "已有文献": [f"{a.get('title')} ({a.get('year')})" for a in articles[:8]],
            "已有知识库片段": [str(doc.get("content") or "")[:200] for doc in docs[:4]],
        }
        task_text = (
            "围绕研究问题执行自主检索：先用 pubmed_search 补充关键文献，"
            "再用 search_knowledge / clinical_guideline 查指南与教材；"
            f"本次最多调用 {max_calls} 次工具。完成后用 3-6 条要点总结证据，并标注来源。"
        )
        try:
            agent = self._build_retrieval_agent(max_calls)
            loop_result = await agent.loop.run(agent, {"question": task_text, "context": context})
        except Exception as exc:  # noqa: BLE001 - degrade to seed evidence
            logger.warning(f"自主检索子 Agent 失败: {exc}")
            warnings.append(f"自主检索子 Agent 失败: {exc}")
            loop_result = {"answer": "", "tool_results": []}
        tool_results = [item for item in (loop_result.get("tool_results") or []) if isinstance(item, dict)]
        extra_articles: List[Dict[str, Any]] = []
        for item in tool_results:
            if item.get("tool") == "pubmed_search" and isinstance(item.get("result"), dict):
                for article in item["result"].get("articles") or []:
                    if isinstance(article, dict):
                        extra_articles.append(article)
        extra_articles = _dedupe_articles(articles + extra_articles)
        if event_sink:
            await event_sink("retrieval", {"tools": len(tool_results), "articles": len(extra_articles)})
        return {
            "answer": str(loop_result.get("answer") or ""),
            "findings": str(loop_result.get("answer") or ""),
            "articles": extra_articles,
            "citations": [_article_citation(article) for article in extra_articles],
            "tool_results": tool_results,
            "agents_involved": ["research_agent"],
            "warnings": warnings,
        }

    def _build_retrieval_agent(self, max_calls: int) -> Any:
        if self.retrieval_agent_factory is not None:
            return self.retrieval_agent_factory(max_calls)
        from agents.research_agent import ResearchAgent
        return ResearchAgent(
            agent_id="research_retrieval",
            config={
                "allowed_tools": self.retrieval_tools,
                "max_iterations": self.retrieval_iterations,
                "max_tool_calls": max_calls,
                "temperature": 0.2,
            },
            llm_client=self._retrieval_llm(),
        )

    def _retrieval_llm(self) -> Any:
        if self._fast_client is None:
            self._fast_client = LLMClient(model_name=self._models["fast"], config=self.model_config)
        return self._fast_client

    # ---- synthesis ------------------------------------------------------
    async def _synthesis(self, question: str, inputs: Dict[str, Any], token_sink, event_sink) -> Dict[str, Any]:
        articles: List[Dict[str, Any]] = []
        for key in ("pubmed", "retrieval"):
            articles.extend((inputs.get(key) or {}).get("articles") or [])
        articles = _dedupe_articles([a for a in articles if isinstance(a, dict)])
        kb_docs = [doc for doc in (inputs.get("kb") or {}).get("docs") or [] if isinstance(doc, dict)]
        findings = str((inputs.get("retrieval") or {}).get("findings") or "").strip()
        evidence = build_evidence(articles, kb_docs, findings)
        warnings: List[str] = []
        if not evidence:
            answer = "未检索到足够证据回答该问题。建议换用更具体的疾病/干预名称，或上传相关指南后再试。"
            warnings.append("没有可用证据，已返回检索空结果说明")
            if token_sink:
                await token_sink(answer)
            return {"answer": answer, "citations": [], "evidence_gate": {"status": "refused"}, "warnings": warnings}
        if event_sink:
            await event_sink("evidence_synthesis", {"documents": len(evidence)})
        report = await self.synthesizer.synthesize_evidence(
            query=question,
            evidence=evidence,
            evidence_trace={"template": "research_task"},
        )
        if event_sink:
            await event_sink("evidence_gate", {"claims": len(report.key_findings), "conflicts": len(report.conflicts)})
        decision = await self.gate.evaluate(question, report)
        answer = compose_final_answer(report, decision)
        if token_sink:
            for chunk in chunk_text(answer):
                await token_sink(chunk)
        if decision.status != "passed":
            warnings.extend(decision.reasons or ["证据门禁未完全通过，回答已保守降级。"])
        if event_sink:
            await event_sink("synthesis", {
                "gate_status": decision.status,
                "citations": len(decision.supported_findings),
                "conflicts": len(report.conflicts),
            })
        return {
            "answer": answer,
            "citations": citations_from(report, decision, evidence),
            "conflicts": report.conflicts,
            "evidence_level": report.evidence_level,
            "confidence": report.confidence,
            "evidence_gate": gate_summary(decision),
            "agents_involved": ["research_template", "evidence_synthesizer", "evidence_gate"],
            "warnings": warnings,
        }


def _article_citation(article: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": article.get("title") or "",
        "url": article.get("url") or "",
        "pmid": article.get("pmid") or "",
        "doi": article.get("doi") or "",
        "year": article.get("year") or "",
        "source": article.get("source") or "pubmed",
    }


def _dedupe_articles(articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    result: List[Dict[str, Any]] = []
    for article in articles:
        key = str(article.get("pmid") or "").strip() or str(article.get("doi") or "").strip().lower() \
            or str(article.get("title") or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(article)
    return result


def _dedupe_docs(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    result: List[Dict[str, Any]] = []
    for doc in docs:
        key = str(doc.get("content") or "")[:120]
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(doc)
    return result
