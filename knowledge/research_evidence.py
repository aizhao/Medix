"""Bridge research evidence into the MedRGAG synthesizer and evidence assessment.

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
from knowledge.trusted_qa import EvidenceAssessment

PUBMED_AUTHORITY = 0.9
_CITATION = re.compile(r"\[((?:kb|web)-[A-Za-z0-9_-]+)\]")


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
    evidence: List[EvidenceDocument],
) -> List[Dict[str, Any]]:
    cited_ids: List[str] = []
    for text in [*report.key_findings, *report.recommendations, report.summary]:
        for identifier in _CITATION.findall(text):
            if identifier not in cited_ids:
                cited_ids.append(identifier)
    index = _source_index(evidence)
    citations: List[Dict[str, Any]] = []
    for position, identifier in enumerate(cited_ids, 1):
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


def compose_final_answer(report: ResearchReport, assessment: EvidenceAssessment) -> str:
    blocks: List[str] = []
    if report.key_findings:
        blocks.append("## 关键发现\n" + "\n".join(f"- {item}" for item in report.key_findings))
    conflicts = [str(item).strip() for item in report.conflicts if str(item).strip()]
    if conflicts:
        blocks.append("## 信息冲突\n" + "\n".join(f"- {item}" for item in conflicts))
    if report.summary:
        blocks.append("## 综合总结\n" + report.summary)
    if report.recommendations:
        blocks.append("## 建议\n" + "\n".join(f"- {item}" for item in report.recommendations))
    if assessment.reasons:
        blocks.append("## 证据增强提示\n" + "\n".join(f"- {item}" for item in assessment.reasons))
    meta = f"证据等级：{report.evidence_level or 'C'} 级；置信度：{report.confidence:.2f}"
    blocks.append("## 证据等级与置信度\n" + meta)
    return "\n\n".join(blocks)


def chunk_text(text: str, size: int = 160) -> List[str]:
    return [text[offset:offset + size] for offset in range(0, len(text), size)] if text else []


__all__ = [
    "build_evidence",
    "citations_from",
    "compose_final_answer",
    "chunk_text",
]
