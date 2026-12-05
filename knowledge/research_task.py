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

import json
import os
import re
from typing import Any, Dict, List, Optional

from loguru import logger

from agents.runtime.planner import Planner, TaskPlan, TaskStep, _extract_json, validate_plan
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

_RESEARCH_CAPABILITIES = {"pico", "pubmed", "kb", "retrieval", "synthesis"}

_RESEARCH_PLAN_PROMPT = """你是循证医学研究规划器。根据用户问题生成一份可执行的研究计划，只输出 JSON。

可用能力 capability：
- pico：解析研究问题并生成 PubMed/知识库检索式，必须第一步且仅一个；
- pubmed：检索 PubMed 文献元数据与摘要；
- kb：检索用户有权访问的私有知识库、指南与教材；
- retrieval：调用研究子 Agent 在预算内补全证据缺口；
- synthesis：综合证据、核验引用并执行证据门禁，必须最后一步且仅一个。

输出格式：
{{
  "task_id": "{task_id}",
  "goal": "研究目标",
  "steps": [
    {{"id": "clarify", "task": "明确人群、干预与结局", "depends_on": [], "capability": "pico", "params": {{}}}},
    {{"id": "literature", "task": "检索相关临床研究", "depends_on": ["clarify"], "capability": "pubmed", "params": {{}}}},
    {{"id": "guidelines", "task": "核对指南与安全证据", "depends_on": ["clarify"], "capability": "kb", "params": {{}}}},
    {{"id": "report", "task": "综合证据并形成可追溯结论", "depends_on": ["literature", "guidelines"], "capability": "synthesis", "params": {{}}}}
  ]
}}

要求：
1. 步骤数 3-8 个，按问题选择检索次数、顺序和并行关系，不要机械套用模板；
2. pico 必须是唯一的第一步；synthesis 必须是唯一最后一步，并依赖所有证据步骤；
3. 至少包含 pubmed、kb、retrieval 中的一种证据检索能力；pubmed 和 kb 各最多一次，额外的证据缺口用 retrieval 补全；
4. retrieval 可设置 params.focus 说明补检索重点，params.max_tools 为 1-12；
5. 其他 params 留空；ID 使用英文短横线，且唯一；
6. 只输出 JSON。

研究问题：{goal}
"""

_RESEARCH_REPLAN_PROMPT = """你是循证医学研究规划器。根据已完成的检索结果复核计划，只输出 JSON。

研究问题：{goal}
当前计划：
{current_plan}
已完成步骤与证据摘要：
{evidence}
剩余工具预算：{remaining_budget}
计划步骤上限：{max_steps}

请判断是否需要补检索。若证据充分，可保留原计划；若有缺口，最多增加 2 个 retrieval 步骤，并调整 synthesis 的依赖。
必须保留所有已完成步骤的 ID、描述、capability、params 和 depends_on；不得删除或改写已完成步骤。
输出完整计划，格式与当前计划一致，并增加顶层 reason 字段说明复核结论或调整原因。
只输出 JSON。
"""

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


def validate_research_plan(plan: TaskPlan, tool_budget: Optional[int] = None) -> List[str]:
    issues = validate_plan(plan)
    if issues:
        return issues
    if not 3 <= len(plan.steps) <= 8:
        issues.append("研究计划必须包含 3-8 个步骤")
    by_id = {step.id: step for step in plan.steps}
    pico = [step for step in plan.steps if step.capability == "pico"]
    synthesis = [step for step in plan.steps if step.capability == "synthesis"]
    evidence_ids = {step.id for step in plan.steps if step.capability in {"pubmed", "kb", "retrieval"}}
    retrieval_budget = 0

    for step in plan.steps:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", step.id):
            issues.append(f"步骤 ID 不合法: {step.id}")
        if not 2 <= len(step.task.strip()) <= 160:
            issues.append(f"步骤描述长度不合法: {step.id}")
        if step.capability not in _RESEARCH_CAPABILITIES:
            issues.append(f"步骤 {step.id} 使用了未知能力: {step.capability}")
        focus = step.params.get("focus")
        if focus is not None and (not isinstance(focus, str) or len(focus) > 300):
            issues.append(f"步骤 {step.id} 的 focus 参数不合法")
        if step.capability == "retrieval":
            max_tools = step.params.get("max_tools", 6)
            if isinstance(max_tools, bool) or not isinstance(max_tools, int) or not 1 <= max_tools <= 12:
                issues.append(f"步骤 {step.id} 的 max_tools 必须为 1-12")
            else:
                retrieval_budget += max_tools

    if len(pico) != 1 or pico[0].depends_on or plan.steps[0].id != pico[0].id:
        issues.append("pico 必须是唯一的第一步")
    if len(synthesis) != 1 or plan.steps[-1].id != synthesis[0].id:
        issues.append("synthesis 必须是唯一的最后一步")
    for capability in ("pubmed", "kb"):
        if sum(step.capability == capability for step in plan.steps) > 1:
            issues.append(f"{capability} 检索步骤只能出现一次")
    if not evidence_ids:
        issues.append("研究计划至少需要一个证据检索步骤")
    for step in plan.steps:
        if step.capability in {"pubmed", "kb", "retrieval"}:
            if not pico or not _depends_on_capability(step, pico[0], by_id):
                issues.append(f"证据步骤 {step.id} 必须依赖 pico")
        if step.capability != "synthesis" and synthesis:
            if not _is_ancestor(step, synthesis[0], by_id):
                issues.append(f"步骤 {step.id} 必须被 synthesis 直接或间接依赖")
    if tool_budget is not None and retrieval_budget > tool_budget:
        issues.append("检索步骤预算超过任务工具预算")
    return issues


def _depends_on_capability(step: TaskStep, target: TaskStep, by_id: Dict[str, TaskStep]) -> bool:
    return target.id in step.depends_on or any(
        _depends_on_capability(by_id[dep], target, by_id) for dep in step.depends_on if dep in by_id
    )


def _is_ancestor(ancestor: TaskStep, descendant: TaskStep, by_id: Dict[str, TaskStep]) -> bool:
    return ancestor.id in descendant.depends_on or any(
        _is_ancestor(ancestor, by_id[dep], by_id) for dep in descendant.depends_on if dep in by_id
    )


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
                TaskStep(id="pico", task="明确研究问题与检索策略", capability="pico"),
                TaskStep(id="pubmed", task="检索 PubMed 临床文献", depends_on=["pico"], capability="pubmed"),
                TaskStep(id="kb", task="检索指南与知识库证据", depends_on=["pico"], capability="kb"),
                TaskStep(id="retrieval", task="补全关键证据缺口", depends_on=["pubmed", "kb"], capability="retrieval", params={"max_tools": self.retrieval_tool_cap}),
                TaskStep(id="synthesis", task="综合证据、核验引用并生成结论", depends_on=["retrieval"], capability="synthesis"),
            ],
        )

    async def build_dynamic_plan(self, task: Dict[str, Any]) -> TaskPlan:
        planner = Planner(self.strong_llm, max_retries=2)
        return await planner.generate_plan(
            str(task["input"] or task["title"]),
            prompt_template=_RESEARCH_PLAN_PROMPT,
            task_id=str(task["id"]),
            validator=lambda plan: validate_research_plan(plan, int(task.get("budget_tools") or 0)),
        )

    async def revise_dynamic_plan(
        self,
        task: Dict[str, Any],
        plan: TaskPlan,
        completed_steps: List[Dict[str, Any]],
        remaining_budget: int,
    ) -> TaskPlan:
        completed_ids = {str(step["id"]) for step in completed_steps}
        previous = {step.id: step for step in plan.steps}
        synthesis = next((step for step in plan.steps if step.capability == "synthesis"), None)
        total_budget = int(task.get("budget_tools") or 0)

        def validator(candidate: TaskPlan) -> List[str]:
            issues = validate_research_plan(candidate, total_budget)
            if len(candidate.steps) > min(8, len(plan.steps) + 2):
                issues.append("一次复核最多增加 2 个步骤")
            if len(candidate.reason) > 300:
                issues.append("计划调整原因不能超过 300 字")
            candidate_steps = {step.id: step for step in candidate.steps}
            for step_id in completed_ids:
                old = previous.get(step_id)
                new = candidate_steps.get(step_id)
                if old is None or new is None:
                    issues.append(f"已完成步骤 {step_id} 必须保留")
                elif old.task != new.task or old.capability != new.capability or old.params != new.params or old.depends_on != new.depends_on:
                    issues.append(f"已完成步骤 {step_id} 不能被修改")
            if synthesis is not None:
                new_synthesis = candidate_steps.get(synthesis.id)
                if new_synthesis is None or new_synthesis.capability != "synthesis" or new_synthesis.task != synthesis.task:
                    issues.append("synthesis 步骤必须保留")
            pending_budget = sum(
                step.params.get("max_tools", 6)
                for step in candidate.steps
                if step.id not in completed_ids and step.capability == "retrieval" and isinstance(step.params.get("max_tools", 6), int)
            )
            if pending_budget > remaining_budget:
                issues.append("新增检索步骤超过剩余工具预算")
            return issues

        planner = Planner(self.strong_llm, max_retries=2)
        return await planner.generate_plan(
            str(task["input"] or task["title"]),
            prompt_template=_RESEARCH_REPLAN_PROMPT,
            task_id=str(task["id"]),
            validator=validator,
            prompt_values={
                "current_plan": json.dumps(plan.to_dict(), ensure_ascii=False),
                "evidence": json.dumps(completed_steps, ensure_ascii=False),
                "remaining_budget": remaining_budget,
                "max_steps": min(8, len(plan.steps) + 2),
            },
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

        capability = step.capability or step.id
        outputs = [value for value in inputs.values() if isinstance(value, dict)]
        pico_step = next((value for value in outputs if value.get("pico")), {})

        async def step_event_sink(stage: str, data: Dict[str, Any]) -> None:
            if event_sink:
                await event_sink(stage, {"plan_step": step.id, "capability": capability, **data})

        with knowledge_scope(owner_id=owner_id, corpus_id=collection_id):
            if capability == "pico":
                return await self._pico(question, step_event_sink)
            if capability == "pubmed":
                return await self._pubmed_step(pico_step, budget_remaining, step_event_sink)
            if capability == "kb":
                return await self._kb_search(
                    pico_step, step_event_sink, owner_id=owner_id, collection_id=collection_id
                )
            if capability == "retrieval":
                return await self._retrieval(
                    question, inputs, budget_remaining, step_event_sink,
                    focus=str(step.params.get("focus") or ""),
                    max_calls=step.params.get("max_tools"),
                )
            if capability == "synthesis":
                return await self._synthesis(question, inputs, token_sink, step_event_sink)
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
        focus: str = "",
        max_calls: Optional[int] = None,
    ) -> Dict[str, Any]:
        outputs = [value for value in inputs.values() if isinstance(value, dict)]
        pico = next((value.get("pico") for value in outputs if value.get("pico")), {})
        articles = [article for value in outputs for article in (value.get("articles") or []) if isinstance(article, dict)]
        docs = [doc for value in outputs for doc in (value.get("docs") or []) if isinstance(doc, dict)]
        articles = _dedupe_articles(articles)
        docs = _dedupe_docs(docs)
        warnings: List[str] = []
        if budget_remaining <= 0:
            return {
                "answer": "检索预算耗尽，使用已有证据。",
                "articles": articles, "citations": [_article_citation(article) for article in articles], "tool_results": [],
                "warnings": ["检索预算耗尽，未执行自主补检索"],
            }
        requested_calls = max_calls if isinstance(max_calls, int) else self.retrieval_tool_cap
        max_calls = min(budget_remaining, requested_calls)
        context = {
            "研究问题": question,
            "PICO": pico,
            "已有文献": [f"{a.get('title')} ({a.get('year')})" for a in articles[:8]],
            "已有知识库片段": [str(doc.get("content") or "")[:200] for doc in docs[:4]],
        }
        if focus:
            context["本次补检索重点"] = focus
        task_text = (
            "围绕研究问题执行自主检索：先用 pubmed_search 补充关键文献，"
            "再用 search_knowledge / clinical_guideline 查指南与教材；"
            f"本次最多调用 {max_calls} 次工具。完成后用 3-6 条要点总结证据，并标注来源。"
        )
        if focus:
            task_text += f" 重点检查：{focus}。"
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
        outputs = [value for value in inputs.values() if isinstance(value, dict)]
        articles = _dedupe_articles([
            article for value in outputs for article in (value.get("articles") or []) if isinstance(article, dict)
        ])
        kb_docs = _dedupe_docs([
            doc for value in outputs for doc in (value.get("docs") or []) if isinstance(doc, dict)
        ])
        findings = "\n".join(
            str(value.get("findings") or "").strip() for value in outputs if str(value.get("findings") or "").strip()
        )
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
