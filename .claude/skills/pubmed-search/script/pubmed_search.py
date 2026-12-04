"""PubMed search skill: citation metadata plus abstracts, no full text."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from loguru import logger

from knowledge.pubmed import PubMedArticle, PubMedClient, PubMedError

_client_override: Optional[PubMedClient] = None
ABSTRACT_LIMIT = 700


def _get_client() -> PubMedClient:
    return _client_override or PubMedClient()


def _format_article(index: int, article: PubMedArticle) -> str:
    lines = []
    journal = article.journal or "未知期刊"
    year = article.year or "未知年份"
    lines.append(f"{index}. {article.title or '(无标题)'} ({journal}, {year})")
    if article.authors:
        lines.append(f"   作者: {article.authors}")
    ids = []
    if article.pmid:
        ids.append(f"PMID: {article.pmid}")
    if article.doi:
        ids.append(f"DOI: {article.doi}")
    if ids:
        lines.append("   " + " | ".join(ids))
    if article.abstract:
        abstract = article.abstract
        if len(abstract) > ABSTRACT_LIMIT:
            abstract = abstract[:ABSTRACT_LIMIT].rstrip() + "..."
        lines.append(f"   摘要: {abstract}")
    if article.url:
        lines.append(f"   链接: {article.url}")
    return "\n".join(lines)


async def pubmed_search(query: str, max_results: int = 3, min_year: int = 0) -> Dict[str, Any]:
    """检索 PubMed 文献元数据与摘要。

    Args:
        query: 检索式，支持 PubMed 语法（如 "metformin AND type 2 diabetes"）
        max_results: 返回条数，1-20，默认 3
        min_year: 仅返回该年及之后的文献；0 表示不限制

    Returns:
        {"success": bool, "articles": [...], "formatted": "...", "error": "..."}
    """
    logger.info(f"PubMed search: {query} (max_results={max_results}, min_year={min_year})")
    try:
        articles: List[PubMedArticle] = await _get_client().search(
            query,
            max_results=max_results,
            min_year=int(min_year) or None,
        )
    except PubMedError as exc:
        logger.warning(f"PubMed search failed: {exc}")
        return {"success": False, "articles": [], "formatted": "", "error": str(exc)}

    if not articles:
        return {
            "success": True,
            "articles": [],
            "formatted": f"PubMed 未检索到与「{query}」相关的文献。",
            "error": "",
        }
    formatted = "\n\n".join(_format_article(index, article) for index, article in enumerate(articles, 1))
    return {
        "success": True,
        "articles": [article.to_dict() for article in articles],
        "formatted": f"【PubMed 检索结果】{query}\n\n{formatted}",
        "error": "",
    }
