"""
Deep Research 完整工作流（Runtime 编排）

把深度研究的六个阶段组织为 TaskPlan，交给 TaskExecutor 按依赖拓扑执行：
检索规划 -> 知识库检索 -> 网络搜索 -> MedRGAG 证据融合 -> 证据综合 -> 报告成稿

- 阶段产物沿依赖链传入下一阶段；
- 支持预算、检查点与失败跳过（由 TaskExecutor 提供）；
- 组件可注入，默认走知识库单例与 EvidenceSynthesizer。
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Optional

from loguru import logger

from agents.runtime.budget_manager import BudgetManager
from agents.runtime.checkpoint import CheckpointStore
from agents.runtime.executor import ExecutionReport, TaskExecutor
from agents.runtime.planner import TaskPlan, TaskStep
from knowledge.deep_research_workflow import DEFAULT_KB_SOURCE_TYPES, get_knowledge_base
from knowledge.evidence_synthesizer import EvidenceSynthesizer, ResearchReport
from knowledge.medrgag import EvidenceDocument, evidence_from_kb, evidence_from_web, rrf_fuse
from knowledge.web_search import SearchResult, WebSearchTool

_STAGES = [
    ("s1", "检索规划", []),
    ("s2", "知识库检索", ["s1"]),
    ("s3", "网络搜索", ["s1"]),
    ("s4", "MedRGAG 证据融合", ["s2", "s3"]),
    ("s5", "证据综合", ["s4"]),
    ("s6", "报告成稿", ["s5"]),
]


class ResearchPipeline:
    """以 Deep Agent Runtime 编排的深度研究完整工作流"""

    def __init__(
        self,
        kb: Optional[Any] = None,
        web_search: Optional[WebSearchTool] = None,
        synthesizer: Optional[EvidenceSynthesizer] = None,
        use_web: bool = True,
        use_kb: bool = True,
        source_types: Optional[List[str]] = None,
        executor: Optional[TaskExecutor] = None,
        checkpoint_store: Optional[CheckpointStore] = None,
        budget: Optional[BudgetManager] = None,
    ):
        self.kb = kb if kb is not None else (get_knowledge_base() if use_kb else None)
        self.web_search = web_search if web_search is not None else (WebSearchTool() if use_web else None)
        self.synthesizer = synthesizer if synthesizer is not None else EvidenceSynthesizer()
        self.source_types = source_types or list(DEFAULT_KB_SOURCE_TYPES)
        self.use_web = use_web
        self.use_kb = use_kb
        self.executor = executor or TaskExecutor(checkpoint_store=checkpoint_store, budget=budget)

    def build_plan(self, question: str) -> TaskPlan:
        return TaskPlan(
            task_id=f"research-{question[:12]}",
            goal=question,
            steps=[TaskStep(id=sid, task=label, depends_on=deps) for sid, label, deps in _STAGES],
        )

    async def run(self, question: str) -> ExecutionReport:
        plan = self.build_plan(question)
        return await self.executor.execute(plan, self._handler(question))

    def _handler(self, question: str):
        async def handle(step: TaskStep, inputs: Dict[str, Any]) -> Dict[str, Any]:
            stage = {
                "s1": lambda: {"question": question, "queries": [question]},
                "s2": lambda: self._retrieve_kb(inputs),
                "s3": lambda: self._search_web(inputs),
                "s4": lambda: self._fuse_evidence(inputs),
                "s5": lambda: self._synthesize(inputs),
                "s6": lambda: self._compose_report(inputs),
            }[step.id]()
            return await stage if hasattr(stage, "__await__") else stage
        return handle

    async def _retrieve_kb(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        question = inputs["s1"]["question"]
        if self.kb is None:
            return {"question": question, "kb_docs": []}
        grouped = self.kb.search_by_sources(question, self.source_types, top_k_per_source=3)
        docs = [doc for group in grouped.values() for doc in group]
        logger.info(f"知识库检索 {len(docs)} 篇")
        return {"question": question, "kb_docs": docs}

    async def _search_web(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        question = inputs["s1"]["question"]
        if self.web_search is None:
            return {"question": question, "web_results": []}
        results = await self.web_search.search_evidence(question, max_results=6)
        logger.info(f"网络检索 {len(results)} 条")
        return {"question": question, "web_results": [asdict(r) for r in results]}

    async def _fuse_evidence(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        question = inputs["s2"]["question"]
        kb_evidence = [evidence_from_kb(doc) for doc in inputs["s2"].get("kb_docs", [])]
        web_evidence = [
            evidence_from_web(SearchResult(**item))
            for item in inputs["s3"].get("web_results", [])
        ]
        fused = rrf_fuse([kb_evidence, web_evidence])
        logger.info(f"RRF 融合 {len(fused)} 条证据")
        return {"question": question, "fused": [asdict(doc) for doc in fused]}

    async def _synthesize(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        question = inputs["s4"]["question"]
        evidence = [EvidenceDocument(**item) for item in inputs["s4"].get("fused", [])]
        report = await self.synthesizer.synthesize_evidence(query=question, evidence=evidence)
        data = asdict(report)
        data["created_at"] = report.created_at.isoformat()
        return {"report": data}

    async def _compose_report(self, inputs: Dict[str, Any]) -> Dict[str, Any]:
        data = inputs["s5"].get("report", {})
        markdown = self.synthesizer.format_report(ResearchReport(
            query=data.get("query", ""),
            key_findings=data.get("key_findings", []),
            evidence_level=data.get("evidence_level", "C"),
            sources=data.get("sources", []),
            confidence=data.get("confidence", 0.0),
            conflicts=data.get("conflicts", []),
            summary=data.get("summary", ""),
            recommendations=data.get("recommendations", []),
            evidence_trace=data.get("evidence_trace", {}),
            unresolved_knowledge=data.get("unresolved_knowledge", []),
        ))
        return {"markdown": markdown, "report": data}
