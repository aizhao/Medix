"""PubMed literature adapter (metadata + abstracts only).

Uses Europe PMC's REST search first (JSON, one round trip) and falls back to
NCBI E-utilities (esearch + efetch XML). Full text is deliberately never
fetched: only citation metadata and abstracts are returned. Both providers
are reachable without an API key; E-utilities callers should stay at or below
3 requests/second, which the default single retry respects in practice.
"""
from __future__ import annotations

import asyncio
import html
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET

import httpx
from loguru import logger

EUROPEPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EUTILS_BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DEFAULT_TIMEOUT = 10.0
_TAG_RE = re.compile(r"<[^>]+>")


class PubMedError(RuntimeError):
    """Raised when every configured provider fails."""


@dataclass
class PubMedArticle:
    pmid: str = ""
    doi: str = ""
    title: str = ""
    abstract: str = ""
    authors: str = ""
    journal: str = ""
    year: str = ""
    pub_date: str = ""
    pub_types: List[str] = field(default_factory=list)
    url: str = ""
    source: str = "pubmed"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    text = html.unescape(_TAG_RE.sub(" ", value))
    return re.sub(r"[ \t]+", " ", text).strip()


def _clean_title(value: Optional[str]) -> str:
    return re.sub(r"\s+", " ", _clean_text(value)).strip()


def _query_with_medline(query: str) -> str:
    text = query.strip()
    if "SRC:" in text.upper():
        return text
    return f"({text}) AND SRC:MED"


class PubMedClient:
    """Async search client with provider fallback and bounded retries."""

    def __init__(
        self,
        timeout: Optional[float] = None,
        source: Optional[str] = None,
        client: Optional[httpx.AsyncClient] = None,
        retries: Optional[int] = None,
    ):
        self.timeout = timeout if timeout is not None else _env_float("MEDIX_PUBMED_TIMEOUT", DEFAULT_TIMEOUT)
        self.source = (source or os.getenv("MEDIX_PUBMED_SOURCE", "auto")).strip().lower()
        if self.source not in {"auto", "europepmc", "eutils"}:
            self.source = "auto"
        self.retries = retries if retries is not None else _env_int("MEDIX_PUBMED_RETRIES", 1)
        self._client = client

    async def search(
        self,
        query: str,
        max_results: int = 5,
        min_year: Optional[int] = None,
        medline_only: bool = True,
    ) -> List[PubMedArticle]:
        """Search PubMed and return metadata plus abstracts.

        ``source=auto`` tries Europe PMC and falls back to E-utilities. Each
        provider is retried ``retries`` times; if all fail, PubMedError is
        raised so callers can record a degraded evidence source.
        """
        if not query or not query.strip():
            return []
        max_results = max(1, min(int(max_results), 20))
        providers = {
            "europepmc": self._search_europepmc,
            "eutils": self._search_eutils,
        }
        order = ["europepmc", "eutils"] if self.source == "auto" else [self.source]
        errors: List[str] = []
        for name in order:
            try:
                return await providers[name](query, max_results, min_year, medline_only)
            except Exception as exc:  # provider failure should not abort auto mode
                errors.append(f"{name}: {exc}")
                logger.warning("PubMed provider {} failed: {}", name, exc)
        raise PubMedError("; ".join(errors) or "no PubMed provider available")

    async def _get_json(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        client = self._client or httpx.AsyncClient(timeout=self.timeout, follow_redirects=True)
        try:
            last: Optional[Exception] = None
            for attempt in range(self.retries + 1):
                try:
                    response = await client.get(url, params=params)
                    response.raise_for_status()
                    return response.json()
                except Exception as exc:
                    last = exc
                    if attempt < self.retries:
                        await asyncio.sleep(0.4 * (attempt + 1))
            assert last is not None
            raise last
        finally:
            if self._client is None:
                await client.aclose()

    async def _get_text(self, url: str, params: Dict[str, Any]) -> str:
        client = self._client or httpx.AsyncClient(timeout=self.timeout, follow_redirects=True)
        try:
            last: Optional[Exception] = None
            for attempt in range(self.retries + 1):
                try:
                    response = await client.get(url, params=params)
                    response.raise_for_status()
                    return response.text
                except Exception as exc:
                    last = exc
                    if attempt < self.retries:
                        await asyncio.sleep(0.4 * (attempt + 1))
            assert last is not None
            raise last
        finally:
            if self._client is None:
                await client.aclose()

    async def _search_europepmc(
        self, query: str, max_results: int, min_year: Optional[int], medline_only: bool
    ) -> List[PubMedArticle]:
        text = _query_with_medline(query) if medline_only else query.strip()
        if min_year:
            text = f"({text}) AND PUB_YEAR:[{int(min_year)} TO 3000]"
        payload = await self._get_json(
            EUROPEPMC_SEARCH_URL,
            {"query": text, "format": "json", "pageSize": max_results, "resultType": "core"},
        )
        results = (payload.get("resultList") or {}).get("result") or []
        return [self._article_from_europepmc(item) for item in results[:max_results]]

    def _article_from_europepmc(self, item: Dict[str, Any]) -> PubMedArticle:
        journal_info = item.get("journalInfo") or {}
        journal = (journal_info.get("journal") or {}).get("title") or item.get("journalTitle") or ""
        pmid = str(item.get("pmid") or "")
        if pmid:
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        else:
            url = f"https://europepmc.org/article/{item.get('source') or 'MED'}/{item.get('id') or ''}"
        pub_types = (item.get("pubTypeList") or {}).get("pubType") or []
        return PubMedArticle(
            pmid=pmid,
            doi=str(item.get("doi") or ""),
            title=_clean_title(item.get("title")),
            abstract=_clean_text(item.get("abstractText")),
            authors=_clean_text(item.get("authorString")),
            journal=_clean_text(journal),
            year=str(journal_info.get("yearOfPublication") or item.get("pubYear") or ""),
            pub_date=str(item.get("firstPublicationDate") or ""),
            pub_types=[str(value) for value in pub_types],
            url=url,
            source="pubmed" if (item.get("source") or "") == "MED" else "europepmc",
        )

    async def _search_eutils(
        self, query: str, max_results: int, min_year: Optional[int], medline_only: bool
    ) -> List[PubMedArticle]:
        params: Dict[str, Any] = {
            "db": "pubmed",
            "term": query.strip(),
            "retmode": "json",
            "retmax": max_results,
            "sort": "relevance",
        }
        if min_year:
            params["mindate"] = str(int(min_year))
            params["maxdate"] = "3000"
            params["datetype"] = "pdat"
        search = await self._get_json(f"{EUTILS_BASE_URL}/esearch.fcgi", params)
        ids = ((search.get("esearchresult") or {}).get("idlist")) or []
        if not ids:
            return []
        fetched = await self._get_text(
            f"{EUTILS_BASE_URL}/efetch.fcgi",
            {"db": "pubmed", "id": ",".join(ids[:max_results]), "retmode": "xml"},
        )
        return self._parse_eutils_xml(fetched)

    def _parse_eutils_xml(self, text: str) -> List[PubMedArticle]:
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise PubMedError(f"invalid PubMed XML: {exc}") from exc
        articles: List[PubMedArticle] = []
        for node in root.iter("PubmedArticle"):
            citation = node.find("MedlineCitation")
            article = citation.find("Article") if citation is not None else None
            if article is None:
                continue
            title_el = article.find("ArticleTitle")
            abstract_parts = []
            for part in article.findall("Abstract/AbstractText"):
                value = _clean_text("".join(part.itertext()))
                if not value:
                    continue
                label = part.get("Label")
                abstract_parts.append(f"{label}: {value}" if label else value)
            authors = []
            for author in article.findall("AuthorList/Author"):
                collective = author.findtext("CollectiveName")
                if collective:
                    authors.append(_clean_text(collective))
                    continue
                last = _clean_text(author.findtext("LastName"))
                initials = _clean_text(author.findtext("Initials"))
                name = " ".join(part for part in (last, initials) if part)
                if name:
                    authors.append(name)
            journal = _clean_text(article.findtext("Journal/Title"))
            pub_date_el = article.find("Journal/JournalIssue/PubDate")
            year = ""
            pub_date = ""
            if pub_date_el is not None:
                year = _clean_text(pub_date_el.findtext("Year"))
                medline_date = _clean_text(pub_date_el.findtext("MedlineDate"))
                month = _clean_text(pub_date_el.findtext("Month"))
                day = _clean_text(pub_date_el.findtext("Day"))
                pub_date = " ".join(part for part in (medline_date or year, month, day) if part).strip()
            pmid = _clean_text(citation.findtext("PMID")) if citation is not None else ""
            doi = ""
            for article_id in node.findall("PubmedData/ArticleIdList/ArticleId"):
                if article_id.get("IdType") == "doi" and article_id.text:
                    doi = article_id.text.strip()
                    break
            if not doi:
                for location in article.findall("ELocationID"):
                    if location.get("EIdType") == "doi" and location.text:
                        doi = location.text.strip()
                        break
            pub_types = [
                _clean_text(pt.text) for pt in article.findall("PublicationTypeList/PublicationType") if pt.text
            ]
            articles.append(
                PubMedArticle(
                    pmid=pmid,
                    doi=doi,
                    title=_clean_title("".join(title_el.itertext()) if title_el is not None else ""),
                    abstract="\n".join(abstract_parts),
                    authors=", ".join(authors),
                    journal=journal,
                    year=year,
                    pub_date=pub_date,
                    pub_types=pub_types,
                    url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
                    source="pubmed",
                )
            )
        return articles
