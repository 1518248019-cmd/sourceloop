"""Label a source as academic, company, news, government or other web content.

The label is a domain/path heuristic. It powers the source badges in the report and lets the
evaluation break results down by content type (the instructor's "academic vs. company content"
question). It never changes a verdict.
"""
from __future__ import annotations

from urllib.parse import urlsplit

KINDS = ("academic", "company", "news", "government", "web")

ACADEMIC_DOMAINS = {
    "arxiv.org", "doi.org", "dx.doi.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov",
    "nature.com", "science.org", "sciencedirect.com", "springer.com", "link.springer.com", "wiley.com",
    "onlinelibrary.wiley.com", "jstor.org", "ssrn.com", "papers.ssrn.com", "acm.org", "dl.acm.org", "ieee.org",
    "ieeexplore.ieee.org", "researchgate.net", "semanticscholar.org", "scholar.google.com", "plos.org",
    "journals.plos.org", "frontiersin.org", "mdpi.com", "biorxiv.org", "medrxiv.org", "cell.com",
    "thelancet.com", "nejm.org", "jamanetwork.com", "bmj.com", "tandfonline.com", "journals.sagepub.com",
    "academic.oup.com", "cambridge.org", "pnas.org", "aclanthology.org", "openreview.net", "proceedings.mlr.press",
    "papers.nips.cc", "proceedings.neurips.cc", "nber.org", "europepmc.org", "cochranelibrary.com",
}
NEWS_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "wsj.com", "bloomberg.com", "cnbc.com",
    "theguardian.com", "washingtonpost.com", "ft.com", "cnn.com", "forbes.com", "techcrunch.com", "theverge.com",
    "npr.org", "economist.com", "axios.com", "wired.com", "businessinsider.com", "latimes.com", "nbcnews.com",
    "cbsnews.com", "abcnews.go.com", "usatoday.com", "politico.com", "arstechnica.com", "scmp.com", "aljazeera.com",
}
GOVERNMENT_DOMAINS = {"who.int", "un.org", "europa.eu", "oecd.org", "worldbank.org", "imf.org"}
# Company filings live on a government site but are company content.
COMPANY_PATHS = ("/newsroom", "/news/", "/press", "/investor", "/investors", "/ir/", "/about", "/company",
                 "/blog", "/sustainability", "/annual-report", "/corporate")
COMPANY_SUBDOMAINS = ("investor.", "investors.", "ir.", "newsroom.", "news.", "press.", "about.", "corporate.", "blog.")


def _matches(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def source_kind(url: str) -> str:
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = (parts.path or "").lower()
    if not host:
        return "web"
    if host.endswith("sec.gov") and ("/archives/edgar" in path or "/cgi-bin/browse-edgar" in path):
        return "company"
    if _matches(host, ACADEMIC_DOMAINS) or host.endswith(".edu") or host.endswith(".ac.uk") or path.endswith(".pdf") and "/papers/" in path:
        return "academic"
    if _matches(host, NEWS_DOMAINS):
        return "news"
    if host.endswith(".gov") or ".gov." in host or _matches(host, GOVERNMENT_DOMAINS):
        return "government"
    if host.startswith(COMPANY_SUBDOMAINS) or any(p in path for p in COMPANY_PATHS):
        return "company"
    # A bare corporate homepage (e.g. apple.com) is the common remaining case for .com sites.
    if host.endswith(".com") and host.count(".") <= 1 and path in ("", "/"):
        return "company"
    return "web"
