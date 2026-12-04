"""Bridge research evidence into the MedRGAG synthesizer and EvidenceGate.

Research inputs carry heterogeneous records (PubMed dicts, KB chunks, a
subagent narrative). This module normalizes them into EvidenceDocuments with
strict provenance: retrieved sources get ``web-``/``kb-`` citation IDs, while
the subagent narrative becomes a generated context that can shape reasoning
but must never be cited.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional

from knowledge.evidence_synthesizer import ResearchReport
from knowledge.medrgag import EvidenceDocument, evidence_from_kb
from knowledge.trusted_qa import EvidenceGateDecision

PUBMED_AUTHORITY = 0.9
_CITATION = re.compile(r"\[((?:kb|web)-[A-Za-z0-9_-]+)\]")

REFUSAL_ANSWER = (
    "## 暂无法提供可靠建议\n\n"
    "目前可用的医学证据不足以支持明确结论，因此不作未经证实的推断。\n\n"
    "如涉及用药、孕产妇、儿童或诊断治疗决策，请咨询医生或药师。"
)


def _stable_doc_id(article: Dict[str, Any]) -> str:
    pmid = str(article.get("pmid") or "").strip()
    if pmid:
        return f"web-pmid{pmid}"
    seed = f"{article.get('url') or ''}|{article.get('title') or ''}"
    return "web-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def build_evidence(
    articles: List[Dict[str, Any]],
    kb_docs: List[Dict[str, Any]],
    findings: str = "",
) -> List[EvidenceDocument]:
    evidence: List[EvidenceDocument] = []
    seen: set[str] = set()
    for article in articles or []:
        if not isinstance(article, dict):
            continue
        identifier = _stable_doc_id(article)
        if identifier in seen:
            continue
        seen.add(identifier)
        text = str(article.get("abstract") or "").strip() or str(article.get("title") or "")
        if not text:
            continue
        evidence.append(EvidenceDocument(
            id=identifier,
            text=text,
            title=str(article.get("title") or ""),
            source_kind="authoritative_web",
            url_or_path=str(article.get("url") or ""),
            authority=PUBMED_AUTHORITY,
            status="retrieved",
            metadata={
                "year": str(article.get("year") or ""),
                "journal": str(article.get("journal") or ""),
                "pmid": str(article.get("pmid") or ""),
                "doi": str(article.get("doi") or ""),
                "domain": "pubmed.ncbi.nlm.nih.gov",
            },
        ))
    for doc in kb_docs or []:
        if not isinstance(doc, dict):
            continue
        item = evidence_from_kb(doc)
        if item.id in seen:
            continue
        seen.add(item.id)
        evidence.append(item)
    findings = str(findings or "").strip()
    if findings:
        evidence.append(EvidenceDocument(
            id="gen-retrieval",
            text=findings,
            title="检索子 Agent 证据摘要",
            source_kind="generated",
            status="retrieved",
        ))
    return evidence


def _source_index(evidence: List[EvidenceDocument]) -> Dict[str, EvidenceDocument]:
    return {doc.id: doc for doc in evidence}


def citations_from(
    report: ResearchReport,
    decision: EvidenceGateDecision,
    evidence: List[EvidenceDocument],
) -> List[Dict[str, Any]]:
    supported_ids: List[str] = []
    for text in [*decision.supported_findings, *decision.supported_recommendations]:
        for identifier in _CITATION.findall(text):
            if identifier not in supported_ids:
                supported_ids.append(identifier)
    index = _source_index(evidence)
    citations: List[Dict[str, Any]] = []
    for position, identifier in enumerate(supported_ids, 1):
        doc = index.get(identifier)
        if doc is not None:
            citations.append({
                "index": position,
                "id": identifier,
                "title": doc.title or identifier,
                "url": doc.url_or_path,
                "source": doc.source_kind,
                "year": str(doc.metadata.get("year") or ""),
                "pmid": str(doc.metadata.get("pmid") or ""),
                "doi": str(doc.metadata.get("doi") or ""),
            })
            continue
        source = next((item for item in report.sources if str(item.get("id")) == identifier), None)
        if source is not None:
            citations.append({
                "index": position,
                "id": identifier,
                "title": source.get("title") or identifier,
                "url": source.get("url") or "",
                "source": source.get("type") or "",
                "year": "",
                "pmid": "",
                "doi": "",
            })
    return citations


def compose_final_answer(report: ResearchReport, decision: EvidenceGateDecision) -> str:
    if decision.status == "refused" or not decision.supported_findings:
        return REFUSAL_ANSWER
    blocks: List[str] = []
    blocks.append("## 关键发现\n" + "\n".join(f"- {item}" for item in decision.supported_findings))
    conflicts = [str(item).strip() for item in report.conflicts if str(item).strip()]
    blocks.append("## 信息冲突\n" + ("\n".join(f"- {item}" for item in conflicts) if conflicts else "无明显冲突。"))
    if report.summary:
        blocks.append("## 综合总结\n" + report.summary)
    if decision.supported_recommendations:
        blocks.append("## 建议\n" + "\n".join(f"- {item}" for item in decision.supported_recommendations))
    meta = f"证据等级：{report.evidence_level or 'C'} 级；置信度：{report.confidence:.2f}"
    blocks.append("## 证据等级与置信度\n" + meta)
    return "\n\n".join(blocks)


def chunk_text(text: str, size: int = 160) -> List[str]:
    return [text[offset:offset + size] for offset in range(0, len(text), size)] if text else []


def gate_summary(decision: EvidenceGateDecision) -> Dict[str, Any]:
    return {
        "status": decision.status,
        "high_risk": decision.high_risk,
        "supported_findings": len(decision.supported_findings),
        "rejected_findings": len(decision.rejected_findings),
        "external_sources": decision.external_source_count,
        "authoritative_sources": decision.authoritative_source_count,
        "verification_mode": decision.verification_mode,
        "reasons": list(decision.reasons),
    }


__all__ = [
    "REFUSAL_ANSWER",
    "build_evidence",
    "citations_from",
    "compose_final_answer",
    "chunk_text",
    "gate_summary",
]
