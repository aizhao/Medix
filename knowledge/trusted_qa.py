"""Evidence-first medical QA with claim-level citation assessment."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from loguru import logger

from core import LLMClient
from core.tracing import trace_stage
from knowledge.deep_research_workflow import DeepResearchWorkflow
from knowledge.evidence_synthesizer import ResearchReport


_CITATION = re.compile(r"\[((?:kb|web)-[A-Za-z0-9_-]+)\]")
_HIGH_RISK = re.compile(
    r"(剂量|用量|停药|换药|处方|禁忌|过量|孕妇|怀孕|妊娠|哺乳|儿童|婴儿|"
    r"肝功能|肾功能|诊断|确诊|治疗方案|手术|急救|drug dose|dosage|pregnan)",
    re.IGNORECASE,
)


@dataclass
class EvidenceAssessment:
    status: str
    high_risk: bool
    supported_findings: List[str] = field(default_factory=list)
    supported_recommendations: List[str] = field(default_factory=list)
    review_findings: List[Dict[str, Any]] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    external_source_count: int = 0
    authoritative_source_count: int = 0
    citation_coverage: float = 0.0
    findings_total: int = 0
    recommendations_total: int = 0
    verification_mode: str = "llm_entailment"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _extract_json(text: str) -> Dict[str, Any]:
    cleaned = str(text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("verification response did not contain JSON")
    value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("verification response was not an object")
    return value


async def _emit_stage(
    event_sink: Optional[Callable[[str, Dict[str, Any]], Awaitable[None]]],
    stage: str,
    label: str,
    status: str = "running",
) -> None:
    if event_sink is None:
        return
    try:
        await event_sink(stage, {"label": label, "status": status})
    except Exception as exc:
        logger.warning(f"Stage event emit failed ({stage}): {exc}")


class EvidenceAssessor:
    """Measure citation support while preserving all generated content."""

    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    async def evaluate(self, question: str, report: ResearchReport) -> EvidenceAssessment:
        sources = {
            str(source.get("id")): source
            for source in report.sources
            if source.get("citation_allowed", True)
            and source.get("type") != "generated"
            and str(source.get("id", "")).startswith(("kb-", "web-"))
        }
        authoritative_ids = {
            source_id for source_id, source in sources.items()
            if float(source.get("authority") or 0.0) >= 0.75
        }
        assessment = EvidenceAssessment(
            status="limited",
            high_risk=bool(_HIGH_RISK.search(question)),
            external_source_count=len(sources),
            authoritative_source_count=len(authoritative_ids),
            findings_total=len(report.key_findings),
            recommendations_total=len(report.recommendations),
        )
        if not sources:
            assessment.reasons.append("未检索到外部来源，生成内容需结合权威资料进一步核验")
            return assessment

        verifiable: List[Dict[str, Any]] = []
        for index, finding in enumerate(report.key_findings):
            cited = list(dict.fromkeys(_CITATION.findall(finding)))
            invalid = [source_id for source_id in cited if source_id not in sources]
            if not cited or invalid:
                assessment.review_findings.append({
                    "kind": "finding",
                    "finding": finding,
                    "reason": "缺少有效引用" if not cited else f"包含无效引用：{', '.join(invalid)}",
                })
                continue
            verifiable.append({"index": index, "kind": "finding", "text": finding, "citation_ids": cited})

        recommendation_offset = len(report.key_findings)
        for position, recommendation in enumerate(report.recommendations):
            cited = list(dict.fromkeys(_CITATION.findall(recommendation)))
            invalid = [source_id for source_id in cited if source_id not in sources]
            if not cited or invalid:
                assessment.review_findings.append({
                    "kind": "recommendation",
                    "finding": recommendation,
                    "reason": "建议缺少有效引用" if not cited else f"建议包含无效引用：{', '.join(invalid)}",
                })
                continue
            verifiable.append({
                "index": recommendation_offset + position,
                "kind": "recommendation",
                "text": recommendation,
                "citation_ids": cited,
            })

        total = len(report.key_findings) + len(report.recommendations)
        assessment.citation_coverage = round(len(verifiable) / total, 2) if total else 0.0
        if not total:
            assessment.reasons.append("尚未形成可评估的结论，建议补充检索资料后复核")
            return assessment
        if not verifiable:
            assessment.reasons.append("生成内容未标注可核验来源，建议补充权威资料后复核")
            return assessment

        evidence_blocks = [
            f"[{source_id}] title={source.get('title', '')}\n{str(source.get('excerpt', ''))[:1600]}"
            for source_id, source in sources.items()
        ]
        claims = [
            {"index": item["index"], "claim": item["text"], "citation_ids": item["citation_ids"]}
            for item in verifiable
        ]
        prompt = f"""你是医学证据核验器。逐条判断 claim 是否被它引用的原文片段直接支持。
不能因为常识正确就判定支持；原文未表达、仅部分相关、推断过度、剂量或人群不一致都必须判为 false。
忽略 claim 末尾的引用标记，只核验实质内容。
只输出 JSON：{{"verdicts":[{{"index":0,"supported":true,"reason":"原文直接支持"}}]}}

问题：{question}
Claims：{json.dumps(claims, ensure_ascii=False)}
Evidence：
{chr(10).join(evidence_blocks)}
"""
        verdicts: Dict[int, Dict[str, Any]] = {}
        try:
            response = await self.llm_client.chat(
                [{"role": "user", "content": prompt}], temperature=0.0, max_tokens=1000
            )
            data = _extract_json(response)
            for item in data.get("verdicts", []):
                if not isinstance(item, dict):
                    continue
                try:
                    verdicts[int(item.get("index"))] = item
                except (TypeError, ValueError):
                    continue
        except Exception as exc:
            logger.warning(f"Evidence entailment verification failed: {exc}")
            assessment.verification_mode = "verification_failed"
            assessment.reasons.append("证据支持性核验暂时不可用，已保留生成内容并标记待核验")

        for item in verifiable:
            verdict = verdicts.get(item["index"], {})
            if verdict.get("supported") is True:
                if item["kind"] == "recommendation":
                    assessment.supported_recommendations.append(item["text"])
                else:
                    assessment.supported_findings.append(item["text"])
            else:
                assessment.review_findings.append({
                    "kind": item["kind"],
                    "finding": item["text"],
                    "reason": str(verdict.get("reason") or "引用与结论的支持关系待核验"),
                })

        if assessment.review_findings:
            assessment.reasons.append(f"{len(assessment.review_findings)} 条生成内容需补充证据或进一步核验")
        if assessment.high_risk and not any(
            set(_CITATION.findall(text)) & authoritative_ids
            for text in assessment.supported_findings
        ):
            assessment.reasons.append("该问题涉及高风险医学决策，请优先核对权威指南并由医生或药师复核")
        if report.evidence_trace.get("degraded_stages"):
            assessment.reasons.append("部分检索阶段不完整，可针对证据缺口补充资料")
        assessment.status = (
            "supported" if not assessment.review_findings
            else "partial" if assessment.supported_findings
            else "limited"
        )
        return assessment


def _compose_answer(report: ResearchReport, assessment: EvidenceAssessment) -> str:
    blocks: List[str] = []
    if report.key_findings:
        blocks.append("## 关键发现\n" + "\n".join(f"- {item}" for item in report.key_findings))
    if report.summary:
        blocks.append("## 综合总结\n" + report.summary)
    conflicts = [str(item).strip() for item in report.conflicts if str(item).strip()]
    if conflicts:
        blocks.append("## 信息冲突\n" + "\n".join(f"- {item}" for item in conflicts))
    if report.recommendations:
        blocks.append("## 建议\n" + "\n".join(f"- {item}" for item in report.recommendations))
    if assessment.reasons:
        blocks.append("## 证据增强提示\n" + "\n".join(f"- {item}" for item in assessment.reasons))
    meta = f"证据等级：{report.evidence_level or 'C'}；置信度：{report.confidence:.2f}"
    blocks.append("## 证据等级与置信度\n" + meta)
    return "\n\n".join(blocks)


def _report_citations(report: ResearchReport) -> List[Dict[str, Any]]:
    valid_ids = {
        str(source.get("id")) for source in report.sources
        if source.get("citation_allowed", True) and source.get("type") != "generated"
    }
    cited_ids = set(_CITATION.findall("\n".join([
        *report.key_findings, *report.recommendations, report.summary,
    ])))
    return [
        source for source in report.sources
        if str(source.get("id")) in cited_ids & valid_ids
    ]


class EvidenceFirstMedicalWorkflow:
    """Backward-compatible MedRGAG evidence stage used by the unified graph."""

    def __init__(
        self,
        llm_client: Optional[LLMClient] = None,
        research_workflow: Optional[DeepResearchWorkflow] = None,
    ):
        self.llm_client = llm_client or LLMClient()
        self.research_workflow = research_workflow or DeepResearchWorkflow(llm_client=self.llm_client)
        self.assessor = EvidenceAssessor(self.llm_client)

    async def run(
        self,
        question: str,
        context: Optional[Dict[str, Any]] = None,
        agent_findings: Optional[List[Dict[str, Any]]] = None,
        event_sink: Optional[Callable[[str, Dict[str, Any]], Awaitable[None]]] = None,
    ) -> Dict[str, Any]:
        # Agent findings are carried into the evidence trace and final synthesis
        # context; retrieved sources remain the only citation-authorized inputs.
        await _emit_stage(event_sink, "evidence_retrieval", "检索并重排医学证据")
        try:
            with trace_stage("evidence_retrieval", "检索与重排证据"):
                try:
                    report = await self.research_workflow.run(
                        question,
                        context=context,
                        agent_findings=agent_findings or [],
                    )
                except TypeError:
                    # Keep lightweight test doubles and legacy research workflows
                    # compatible while the unified stage is being adopted.
                    report = await self.research_workflow.run(question)
        finally:
            pass
        await _emit_stage(event_sink, "evidence_assessment", "评估引用支持并标注待核验内容")
        with trace_stage("evidence_assessment", "评估证据支持性"):
            assessment = await self.assessor.evaluate(question, report)
        trace = dict(report.evidence_trace or {})
        trace["evidence_assessment"] = assessment.to_dict()
        trace["pipeline"] = "medrgag_evidence_stage"
        trace["agent_findings_count"] = len(agent_findings or [])

        answer = _compose_answer(report, assessment)
        return {
            "answer": answer,
            "mode": "evidence_augmented",
            "swarm_enabled": False,
            "agents_involved": ["medrgag_pipeline", "evidence_assessor"],
            "suggestions": report.recommendations[:5],
            "citations": _report_citations(report),
            "evidence_assessment": assessment.to_dict(),
            "evidence_trace": trace,
            "warnings": list(assessment.reasons),
            "disclaimer": "以上内容由检索证据与模型知识协同生成，仅供健康信息参考，不能替代医生诊断和治疗。",
        }


__all__ = ["EvidenceFirstMedicalWorkflow", "EvidenceAssessor", "EvidenceAssessment"]
