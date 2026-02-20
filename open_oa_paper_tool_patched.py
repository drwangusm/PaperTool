from __future__ import annotations
import argparse
import csv
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Tuple

import requests
import pandas as pd
from dateutil import parser as dtparser
from tqdm import tqdm
from urllib.parse import urlparse, urljoin

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

os.environ.setdefault("PYTHONIOENCODING", "utf-8")

ARXIV_ENDPOINT = "http://export.arxiv.org/api/query"
OPENALEX_ENDPOINT = "https://api.openalex.org/works"
CROSSREF_ENDPOINT = "https://api.crossref.org/works"
SEMANTIC_SCHOLAR_ENDPOINT = "https://api.semanticscholar.org/graph/v1/paper/search"
USER_AGENT = "OpenOAPaperTool/1.0 (mailto:example@example.com)"
DEFAULT_RATE = 3.0
REQUEST_TIMEOUT = 20
RETRY = 3
SLEEP_JITTER = (0.1, 0.5)

CSV_COLUMNS = [
    "rank","title","authors","year","venue","doi","arxiv_id","source",
    "is_oa","license","oa_url","oa_host","landing_url",
    "has_code","code_url","has_diagram","keywords_hit","note",
    # 下载写回字段（你之前要求的）
    "pdf_path","download_status","download_reason",
    # 非OA出版商字段
    "publisher","publisher_category","access_type","journal_name","volume","issue","pages",
]

PUBLISHER_HINTS = [
    "springer","nature","ieee","sciencedirect","wiley","acs","acm",
    "frontiersin","mdpi","royalsociety","oup","cambridge","tandfonline","sagepub"
]
TOP_HOST_HINTS = [
    "openaccess.thecvf.com","cvf.com","neurips.cc","papers.nips.cc",
    "iclr.cc","proceedings.mlr.press","jmlr.org","aclanthology.org",
    "aaai.org","ijcai.org"
]
TOP_VENUE_HINTS = [
    "cvpr","iccv","eccv","neurips","nips","iclr","icml",
    "acl","emnlp","naacl","coling","aaai","ijcai","jmlr","tpami","ijcv"
]

# 非OA出版商分类
NON_OA_PUBLISHERS = {
    "Elsevier": {
        "hosts": ["sciencedirect.com", "elsevier.com"],
        "keywords": ["sciencedirect", "elsevier"],
        "oa_status": "non_oa",
        "category": "major_publisher"
    },
    "Springer": {
        "hosts": ["springer.com", "link.springer.com"],
        "keywords": ["springer"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "Wiley": {
        "hosts": ["wiley.com", "onlinelibrary.wiley.com"],
        "keywords": ["wiley"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "IEEE": {
        "hosts": ["ieee.org", "ieeexplore.ieee.org"],
        "keywords": ["ieee"],
        "oa_status": "hybrid",
        "category": "society"
    },
    "ACM": {
        "hosts": ["acm.org", "dl.acm.org"],
        "keywords": ["acm"],
        "oa_status": "hybrid",
        "category": "society"
    },
    "ACS": {
        "hosts": ["acs.org", "pubs.acs.org"],
        "keywords": ["acs", "american chemical society"],
        "oa_status": "hybrid",
        "category": "society"
    },
    "APS": {
        "hosts": ["aps.org", "journals.aps.org"],
        "keywords": ["aps", "physical society"],
        "oa_status": "hybrid",
        "category": "society"
    },
    "Nature": {
        "hosts": ["nature.com"],
        "keywords": ["nature"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "Science": {
        "hosts": ["science.org", "sciencemag.org"],
        "keywords": ["sciencemag", "science journal"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "Taylor & Francis": {
        "hosts": ["tandfonline.com"],
        "keywords": ["taylor", "francis"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "SAGE": {
        "hosts": ["sagepub.com", "journals.sagepub.com"],
        "keywords": ["sage"],
        "oa_status": "hybrid",
        "category": "major_publisher"
    },
    "Oxford": {
        "hosts": ["oup.com", "oxfordjournals.org"],
        "keywords": ["oxford", "oup"],
        "oa_status": "hybrid",
        "category": "university_press"
    },
    "Cambridge": {
        "hosts": ["cambridge.org"],
        "keywords": ["cambridge"],
        "oa_status": "hybrid",
        "category": "university_press"
    }
}

# 出版商访问类型
PUBLISHER_ACCESS_TYPES = {
    "open_access": "完全开放获取",
    "hybrid": "混合OA（部分收费）",
    "non_oa": "传统订阅（需机构访问）",
    "unknown": "未知"
}

# -------------------- venue enrichment --------------------
def infer_venue_from_urls(venue: str, landing_url: str, oa_url: str, source: str) -> str:
    """
    Infer a human-friendly venue/publisher/journal name when OpenAlex venue is empty.
    Examples: CVPR / ICCV / ECCV / NeurIPS / IEEE Access / IEEE Xplore / MDPI / Springer ...
    """
    v = (venue or "").strip()
    if v:
        return v

    url = (landing_url or oa_url or "").strip()
    host = urlparse(url).netloc.lower() if url else ""
    path = urlparse(url).path.lower() if url else ""
    full = (host + path).lower()

    # CVF OpenAccess (CVPR/ICCV/ECCV)
    if "openaccess.thecvf.com" in host or host.endswith("cvf.com"):
        # /CVPR2024/html/... or /ICCV2023/html/...
        m = re.search(r"/(cvpr|iccv|eccv)(\d{4})", full, re.I)
        if not m:
            m = re.search(r"/(cvpr|iccv|eccv)\s*(\d{4})", full, re.I)
        if m:
            return m.group(1).upper()
        return "CVF OpenAccess"

    # Major conference portals
    if "neurips.cc" in host or "papers.nips.cc" in host:
        return "NeurIPS"
    if "iclr.cc" in host:
        return "ICLR"
    if "proceedings.mlr.press" in host:
        return "PMLR"
    if "aclanthology.org" in host:
        return "ACL Anthology"
    if "aaai.org" in host:
        return "AAAI"
    if "ijcai.org" in host:
        return "IJCAI"
    if "jmlr.org" in host:
        return "JMLR"

    # IEEE: try to give more specific name if possible
    if "ieeexplore.ieee.org" in host:
        # 很多 IEEE Access 文章页会带 “IEEE Access” 出现在页面/引用里，但 URL 不稳定
        # 这里先标平台，若 OpenAlex 有 source.display_name 会覆盖成更具体（IEEE Access）
        return "IEEE Xplore"

    # Publishers / platforms
    if "mdpi.com" in host:
        return "MDPI"
    if "springer.com" in host:
        return "Springer"
    if "nature.com" in host:
        return "Nature"
    if "sciencedirect.com" in host:
        return "ScienceDirect"
    if "wiley.com" in host or "onlinelibrary.wiley.com" in host:
        return "Wiley"
    if "tandfonline.com" in host:
        return "Taylor & Francis"
    if "sagepub.com" in host:
        return "SAGE"
    if "acm.org" in host:
        return "ACM"

    if source == "arxiv" or "arxiv.org" in host:
        return "arXiv"

    return "unknown"


def _sleep_with_rate(rate: float):
    import random
    base = 1.0 / max(rate, 0.1)
    time.sleep(base + random.uniform(*SLEEP_JITTER))

def _http_get(url: str, params: Optional[dict] = None) -> Optional[requests.Response]:
    headers = {"User-Agent": USER_AGENT}
    for i in range(RETRY):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(1.2 * (i + 1))
    return None

def _norm_title(t: str) -> str:
    t = re.sub(r"\s+", " ", t or "").strip().lower()
    t = re.sub(r"[^a-z0-9\s]", "", t)
    return t

def _extract_github(text: str) -> Optional[str]:
    if not text:
        return None
    m = re.search(r"https?://github\.com/[\w\-]+/[\w\-\.]+", text, re.I)
    return m.group(0) if m else None

def is_top_host(host: str) -> bool:
    host = (host or "").lower()
    return any(h in host for h in TOP_HOST_HINTS)

def is_top_venue(venue: str) -> bool:
    v = (venue or "").lower()
    return any(k in v for k in TOP_VENUE_HINTS)

@dataclass
class Paper:
    title: str
    authors: str
    year: Optional[int]
    venue: str
    doi: str
    arxiv_id: str
    source: str
    is_oa: int
    license: str
    oa_url: str
    landing_url: str
    has_code: int
    code_url: str
    has_diagram: int
    keywords_hit: str
    note: str
    # download write-back
    pdf_path: str = ""
    download_status: str = ""
    download_reason: str = ""
    # 非OA出版商相关字段
    publisher: str = ""  # 出版商名称
    publisher_category: str = ""  # 出版商类别
    access_type: str = ""  # 访问类型：open_access, hybrid, non_oa
    journal_name: str = ""  # 期刊名称
    volume: str = ""  # 卷号
    issue: str = ""  # 期号
    pages: str = ""  # 页码

    def key(self) -> Tuple[str, str, str]:
        return (_norm_title(self.title), (self.doi or "").lower(), (self.arxiv_id or "").lower())

    def infer_publisher_info(self) -> None:
        """根据URL和venue推断出版商信息"""
        url = (self.oa_url or self.landing_url or "").strip()
        venue = (self.venue or "").lower()
        
        if not url:
            return
            
        host = urlparse(url).netloc.lower()
        
        for pub_name, pub_info in NON_OA_PUBLISHERS.items():
            # 检查域名匹配
            if any(h in host for h in pub_info["hosts"]):
                self.publisher = pub_name
                self.publisher_category = pub_info["category"]
                self.access_type = pub_info["oa_status"]
                return
            
            # 检查关键词匹配
            if any(kw in venue for kw in pub_info["keywords"]):
                self.publisher = pub_name
                self.publisher_category = pub_info["category"]
                self.access_type = pub_info["oa_status"]
                return
        
        # 默认设置
        if self.is_oa:
            self.access_type = "open_access"
        else:
            self.access_type = "unknown"


def search_arxiv(query_terms: List[str], year_from: Optional[int], year_to: Optional[int], max_results: int) -> List[Paper]:
    query = " ".join([f"all:{q}" for q in query_terms])
    params = {"search_query": query, "start": 0, "max_results": max_results,
              "sortBy": "submittedDate", "sortOrder": "descending"}
    r = _http_get(ARXIV_ENDPOINT, params)
    papers: List[Paper] = []
    if not r:
        return papers
    text = r.text
    entries = re.split(r"<entry>", text)[1:]
    for e in entries:
        try:
            title = re.search(r"<title>([\s\S]*?)</title>", e).group(1).strip()
            title = re.sub(r"\s+", " ", title)
        except Exception:
            title = ""
        try:
            authors = ", ".join(re.findall(r"<name>(.*?)</name>", e))
        except Exception:
            authors = ""
        try:
            published = re.search(r"<published>(.*?)</published>", e).group(1)
            year = dtparser.parse(published).year
        except Exception:
            year = None
        try:
            arxiv_id = re.search(r"<id>http://arxiv.org/abs/(.*?)</id>", e).group(1)
        except Exception:
            arxiv_id = ""
        landing_url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else ""
        oa_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf" if arxiv_id else ""
        license_ = "arXiv-OA"
        if year_from and year and year < year_from:
            continue
        if year_to and year and year > year_to:
            continue
        papers.append(Paper(
            title=title, authors=authors, year=year,
            venue="arXiv", doi="", arxiv_id=arxiv_id, source="arxiv",
            is_oa=1, license=license_, oa_url=oa_url, landing_url=landing_url,
            has_code=0, code_url="", has_diagram=0, keywords_hit="", note=""
        ))
    return papers


def pick_oa_location(locations: list) -> Tuple[str, str]:
    if not locations:
        return "", ""
    best_pub = best_repo = best_arxiv = None
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        pdf = loc.get("url_for_pdf") or ""
        land = loc.get("landing_page_url") or loc.get("url") or ""
        host = urlparse(pdf or land).netloc.lower()
        if not (pdf or land):
            continue
        if "arxiv.org" in host:
            best_arxiv = (pdf, land)
        elif any(h in host for h in PUBLISHER_HINTS) or is_top_host(host):
            best_pub = best_pub or (pdf, land)
        else:
            best_repo = best_repo or (pdf, land)
    return best_pub or best_repo or best_arxiv or ("", "")


def search_openalex(query_terms: List[str], year_from: Optional[int], year_to: Optional[int], max_results: int) -> List[Paper]:
    per_page = min(200, max_results)
    page = 1
    fetched = 0
    papers: List[Paper] = []

    filters = []
    if year_from:
        filters.append(f"from_publication_date:{year_from}-01-01")
    if year_to:
        filters.append(f"to_publication_date:{year_to}-12-31")
    filter_str = ",".join(filters)

    while fetched < max_results:
        params = {
            "filter": f"title.search:{' '.join(query_terms)}" + ("," + filter_str if filter_str else ""),
            "per_page": per_page, "page": page,
            "sort": "publication_date:desc"
        }

        r = _http_get(OPENALEX_ENDPOINT, params)
        if not r:
            break
        data = r.json()
        results = data.get("results", [])
        if not results:
            break

        for w in results:
            title = w.get("title") or ""
            year = w.get("publication_year")

            # 1) venue: prefer host_venue.display_name
            venue = ((w.get("host_venue") or {}).get("display_name") or "").strip()

            # 2) fallback: primary_location.source.display_name (often journal name like "IEEE Access")
            if not venue:
                venue = (((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "").strip()

            doi = (w.get("doi") or "").replace("https://doi.org/", "")
            is_oa = 1 if w.get("is_oa") else 0
            license_ = (w.get("best_oa_location") or {}).get("license") or ""

            oa_url, landing_url = pick_oa_location(w.get("locations") or [])
            if not oa_url:
                oa_url = (w.get("best_oa_location") or {}).get("url_for_pdf") or ""
            if not landing_url:
                landing_url = (w.get("primary_location") or {}).get("landing_page_url") or ""

            # 3) enrich if still empty
            venue = infer_venue_from_urls(venue, landing_url, oa_url, source="openalex")

            authors = ", ".join([a.get("author", {}).get("display_name", "") for a in (w.get("authorships") or [])])

            arxiv_id = ""
            for loc in (w.get("locations") or []):
                u = (loc or {}).get("url") or ""
                m = re.search(r"arxiv\.org/(abs|pdf)/([\w\.\-]+)", u)
                if m:
                    arxiv_id = m.group(2)
                    break
            if (not oa_url) and arxiv_id:
                oa_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
                is_oa = 1

            code_url = None
            for loc in (w.get("locations") or []):
                u = (loc or {}).get("landing_page_url") or ""
                gh = _extract_github(u)
                if gh:
                    code_url = gh
                    break

            papers.append(Paper(
                title=title, authors=authors, year=year,
                venue=venue, doi=doi, arxiv_id=arxiv_id,
                source="openalex", is_oa=is_oa, license=license_,
                oa_url=oa_url or "", landing_url=landing_url or "",
                has_code=1 if code_url else 0, code_url=code_url or "",
                has_diagram=0, keywords_hit="", note="",
            ))

        fetched += len(results)
        page += 1
        _sleep_with_rate(DEFAULT_RATE)

    return papers


def search_crossref(query_terms: List[str], year_from: Optional[int], year_to: Optional[int], max_results: int, 
                   publisher_filter: Optional[List[str]] = None) -> List[Paper]:
    """
    使用CrossRef API搜索论文，支持非OA出版商
    
    Args:
        query_terms: 搜索关键词列表
        year_from: 起始年份
        year_to: 截止年份
        max_results: 最大结果数
        publisher_filter: 出版商筛选列表，如["Elsevier", "Springer"]
    """
    papers: List[Paper] = []
    rows = min(100, max_results)  # CrossRef限制每页最多100条
    offset = 0
    
    # 构建查询
    query = " ".join(query_terms)
    
    while len(papers) < max_results:
        params = {
            "query": query,
            "rows": rows,
            "offset": offset,
            "sort": "relevance",
            "order": "desc",
            "select": "DOI,title,author,created,published-print,publisher,container-title,link,subtype,page,volume,issue"
        }
        
        # 添加年份过滤
        if year_from:
            params["filter"] = f"from-pub-date:{year_from}"
        if year_to:
            filter_str = params.get("filter", "")
            params["filter"] = filter_str + f",until-pub-date:{year_to}" if filter_str else f"until-pub-date:{year_to}"
        
        headers = {"User-Agent": USER_AGENT}
        
        try:
            r = requests.get(CROSSREF_ENDPOINT, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                print(f"[WARN] CrossRef API返回错误码: {r.status_code}")
                break
            
            data = r.json()
            items = data.get("message", {}).get("items", [])
            
            if not items:
                break
            
            for item in items:
                # 提取标题
                titles = item.get("title", [])
                title = titles[0] if titles else ""
                
                # 提取作者
                authors_list = item.get("author", [])
                authors = ", ".join([
                    f"{a.get('given', '')} {a.get('family', '')}".strip()
                    for a in authors_list[:5]  # 限制作者数量
                ])
                
                # 提取年份
                year = None
                pub_date = item.get("published-print", {}).get("date-parts", [])
                if not pub_date:
                    pub_date = item.get("created", {}).get("date-parts", [])
                if pub_date and len(pub_date[0]) > 0:
                    year = pub_date[0][0]
                
                # 提取DOI
                doi = item.get("DOI", "")
                
                # 提取期刊/venue
                container = item.get("container-title", [])
                journal_name = container[0] if container else ""
                
                # 提取出版商
                publisher = item.get("publisher", "")
                
                # 提取链接
                links = item.get("link", [])
                landing_url = links[0].get("URL", "") if links else f"https://doi.org/{doi}" if doi else ""
                
                # 提取卷号、期号、页码
                volume = item.get("volume", "")
                issue = item.get("issue", "")
                pages = item.get("page", "")
                
                # 检查出版商筛选
                if publisher_filter and publisher:
                    if not any(p.lower() in publisher.lower() for p in publisher_filter):
                        continue
                
                paper = Paper(
                    title=title,
                    authors=authors,
                    year=year,
                    venue=journal_name,
                    doi=doi,
                    arxiv_id="",
                    source="crossref",
                    is_oa=0,  # CrossRef默认标记为非OA
                    license="",
                    oa_url="",
                    landing_url=landing_url,
                    has_code=0,
                    code_url="",
                    has_diagram=0,
                    keywords_hit="",
                    note="",
                    publisher=publisher,
                    journal_name=journal_name,
                    volume=volume,
                    issue=issue,
                    pages=pages
                )
                
                # 推断出版商信息
                paper.infer_publisher_info()
                papers.append(paper)
                
                if len(papers) >= max_results:
                    break
            
            offset += rows
            _sleep_with_rate(DEFAULT_RATE)
            
        except Exception as e:
            print(f"[WARN] CrossRef搜索出错: {e}")
            break
    
    print(f"[INFO] CrossRef返回 {len(papers)} 条")
    return papers


def search_semantic_scholar(query_terms: List[str], year_from: Optional[int], year_to: Optional[int], 
                           max_results: int, fields: Optional[List[str]] = None) -> List[Paper]:
    """
    使用Semantic Scholar API搜索论文
    这个API提供良好的非OA论文覆盖和引用信息
    
    Args:
        query_terms: 搜索关键词列表
        year_from: 起始年份
        year_to: 截止年份
        max_results: 最大结果数
        fields: 要获取的额外字段
    """
    papers: List[Paper] = []
    limit = min(100, max_results)
    offset = 0
    
    # 默认字段
    default_fields = [
        "paperId", "title", "authors", "year", "venue", "publicationVenue",
        "openAccessPdf", "externalIds", "fieldsOfStudy", "publicationTypes",
        "citationCount", "referenceCount", "isOpenAccess"
    ]
    fields = fields or default_fields
    
    query = " ".join(query_terms)
    
    while len(papers) < max_results:
        params = {
            "query": query,
            "limit": limit,
            "offset": offset,
            "fields": ",".join(fields)
        }
        
        # 添加年份过滤（通过publicationDate过滤器）
        filters = []
        if year_from:
            filters.append(f"year>={year_from}")
        if year_to:
            filters.append(f"year<={year_to}")
        if filters:
            params["publicationDateOrYear"] = f"{year_from or 1900}:{year_to or 2100}"
        
        headers = {"User-Agent": USER_AGENT}
        
        try:
            r = requests.get(SEMANTIC_SCHOLAR_ENDPOINT, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                print(f"[WARN] Semantic Scholar API返回错误码: {r.status_code}")
                if r.status_code == 429:
                    print("[INFO] 速率限制，等待更长时间...")
                    time.sleep(5)
                    continue
                break
            
            data = r.json()
            items = data.get("data", [])
            total = data.get("total", 0)
            
            if not items:
                break
            
            for item in items:
                # 提取基本信息
                title = item.get("title", "")
                year = item.get("year")
                
                # 提取作者
                authors_list = item.get("authors", [])
                authors = ", ".join([a.get("name", "") for a in authors_list[:5]])
                
                # 提取venue/期刊信息
                venue = item.get("venue", "")
                pub_venue = item.get("publicationVenue", {})
                if not venue and pub_venue:
                    venue = pub_venue.get("name", "")
                
                # 提取DOI
                external_ids = item.get("externalIds", {})
                doi = external_ids.get("DOI", "")
                arxiv_id = external_ids.get("ArXiv", "")
                
                # 提取OA信息
                is_oa = 1 if item.get("isOpenAccess") else 0
                oa_pdf = item.get("openAccessPdf", {})
                oa_url = oa_pdf.get("url", "") if oa_pdf else ""
                
                # 提取出版商信息（从venue推断）
                publisher = ""
                if pub_venue:
                    publisher = pub_venue.get("publisher", "")
                
                # 构建landing URL
                paper_id = item.get("paperId", "")
                landing_url = f"https://www.semanticscholar.org/paper/{paper_id}" if paper_id else ""
                
                paper = Paper(
                    title=title,
                    authors=authors,
                    year=year,
                    venue=venue,
                    doi=doi,
                    arxiv_id=arxiv_id,
                    source="semantic_scholar",
                    is_oa=is_oa,
                    license="",
                    oa_url=oa_url,
                    landing_url=landing_url,
                    has_code=0,
                    code_url="",
                    has_diagram=0,
                    keywords_hit="",
                    note=f"引用数: {item.get('citationCount', 0)}",
                    publisher=publisher,
                    journal_name=venue
                )
                
                # 推断出版商信息
                paper.infer_publisher_info()
                papers.append(paper)
                
                if len(papers) >= max_results:
                    break
            
            offset += limit
            _sleep_with_rate(DEFAULT_RATE * 0.5)  # Semantic Scholar允许更快请求
            
            # 检查是否还有更多结果
            if offset >= total:
                break
                
        except Exception as e:
            print(f"[WARN] Semantic Scholar搜索出错: {e}")
            break
    
    print(f"[INFO] Semantic Scholar返回 {len(papers)} 条")
    return papers


def search_non_oa_publishers(query_terms: List[str], year_from: Optional[int], year_to: Optional[int],
                            max_results: int, publishers: Optional[List[str]] = None,
                            use_crossref: bool = True, use_semantic_scholar: bool = True) -> List[Paper]:
    """
    专门搜索非OA出版商的论文
    
    Args:
        query_terms: 搜索关键词
        year_from: 起始年份
        year_to: 截止年份
        max_results: 最大结果数
        publishers: 指定要搜索的出版商列表，None表示搜索所有
        use_crossref: 是否使用CrossRef
        use_semantic_scholar: 是否使用Semantic Scholar
    """
    all_papers = []
    
    # 计算每个源的结果数
    per_source = max_results // 2 if (use_crossref and use_semantic_scholar) else max_results
    
    if use_crossref:
        print(f"[INFO] 使用 CrossRef 搜索非OA出版商...")
        crossref_papers = search_crossref(
            query_terms, year_from, year_to, per_source, 
            publisher_filter=publishers
        )
        all_papers.extend(crossref_papers)
    
    if use_semantic_scholar:
        print(f"[INFO] 使用 Semantic Scholar 搜索非OA出版商...")
        ss_papers = search_semantic_scholar(
            query_terms, year_from, year_to, per_source
        )
        # 筛选非OA或混合OA的论文
        ss_papers = [p for p in ss_papers if p.access_type in ["non_oa", "hybrid", "unknown"]]
        all_papers.extend(ss_papers)
    
    # 去重
    seen = set()
    unique_papers = []
    for p in all_papers:
        key = (p.doi.lower() if p.doi else "", _norm_title(p.title))
        if key not in seen and key != ("", ""):
            seen.add(key)
            unique_papers.append(p)
    
    print(f"[INFO] 非OA出版商搜索结果：去重后 {len(unique_papers)} 条")
    return unique_papers[:max_results]


def write_csv(papers: List[Paper], csv_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)) or ".", exist_ok=True)
    rows = []
    for i, p in enumerate(papers, 1):
        oa_host = urlparse(p.oa_url or p.landing_url or "").netloc
        # 确保Paper对象有新字段
        publisher = getattr(p, 'publisher', '')
        publisher_category = getattr(p, 'publisher_category', '')
        access_type = getattr(p, 'access_type', '')
        journal_name = getattr(p, 'journal_name', '')
        volume = getattr(p, 'volume', '')
        issue = getattr(p, 'issue', '')
        pages = getattr(p, 'pages', '')
        
        row = [
            i, p.title, p.authors, p.year or "", p.venue, p.doi, p.arxiv_id, p.source,
            p.is_oa, p.license, p.oa_url, oa_host, p.landing_url,
            p.has_code, p.code_url, p.has_diagram, p.keywords_hit, p.note,
            p.pdf_path, p.download_status, p.download_reason,
            publisher, publisher_category, access_type, journal_name, volume, issue, pages
        ]
        rows.append(row)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(rows)


# -------------------- download utils (你原有逻辑保留) --------------------
def _is_pdf_url_okay(url: str) -> bool:
    if not url or not url.lower().startswith(("http://", "https://")):
        return False
    try:
        r = requests.head(url, allow_redirects=True, timeout=REQUEST_TIMEOUT,
                          headers={"User-Agent": "Mozilla/5.0"})
        ctype = (r.headers.get("Content-Type", "") or "").lower()
        if r.status_code == 200 and ("pdf" in ctype or ctype == "" or ctype.startswith("application/octet-stream")):
            return True
    except requests.RequestException:
        pass
    try:
        r = requests.get(url, allow_redirects=True, timeout=REQUEST_TIMEOUT, stream=True,
                         headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-1023"})
        ctype = (r.headers.get("Content-Type", "") or "").lower()
        if r.status_code in (200, 206) and ("pdf" in ctype or ctype == "" or ctype.startswith("application/octet-stream")):
            for chunk in r.iter_content(chunk_size=256):
                if chunk:
                    return True
            return True
    except requests.RequestException:
        pass
    return False


def _get_final_landing(landing_url: str) -> Tuple[str, str]:
    if not landing_url:
        return "", ""
    try:
        r = requests.get(landing_url, allow_redirects=True, timeout=REQUEST_TIMEOUT,
                         headers={"User-Agent": "Mozilla/5.0"})
        return (r.url or landing_url), (r.text or "")
    except requests.RequestException:
        return "", ""


def _guess_pdf_from_rules(final_url: str) -> List[str]:
    if not final_url:
        return []
    u = urlparse(final_url)
    host = u.netloc.lower()
    path = (u.path or "")
    cands = []

    if "aclanthology.org" in host:
        cands.append(final_url if final_url.lower().endswith(".pdf") else final_url.rstrip("/") + ".pdf")
    if "proceedings.mlr.press" in host and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")
    if ("openaccess.thecvf.com" in host or host.endswith("cvf.com")) and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")
    if "jmlr.org" in host and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")
    if "mdpi.com" in host and not final_url.lower().endswith(".pdf"):
        cands.append(final_url.rstrip("/") + ".pdf")
    if "springer.com" in host and "/article/" in path:
        doi = path.split("/article/")[-1]
        cands.append(urljoin(f"{u.scheme}://{u.netloc}", f"/content/pdf/{doi}.pdf"))
    if "sagepub.com" in host and "/doi/" in path:
        cands.append(final_url.replace("/doi/", "/doi/pdf/"))
    if ("wiley.com" in host or "onlinelibrary.wiley.com" in host) and "/doi/" in path:
        cands.append(final_url.replace("/doi/abs/", "/doi/pdf/").replace("/doi/full/", "/doi/pdf/"))
    if "tandfonline.com" in host and "/doi/" in path:
        cands.append(final_url.replace("/doi/full/", "/doi/pdf/"))
    if "acm.org" in host and "/doi/" in path and "/pdf/" not in path:
        cands.append(final_url.replace("/doi/", "/doi/pdf/"))
    if "nature.com" in host and "/articles/" in path and not final_url.lower().endswith(".pdf"):
        cands.append(final_url.rstrip("/") + ".pdf")

    if "ieeexplore.ieee.org" in host:
        m = re.search(r"arnumber=(\d+)", final_url) or re.search(r"/document/(\d+)", path)
        if m:
            aid = m.group(1)
            cands.append(f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber={aid}")

    if "arxiv.org" in host:
        m = re.search(r"arxiv\.org/(abs|pdf)/([\w\.\-]+)", final_url, re.I)
        if m:
            cands.append(f"https://arxiv.org/pdf/{m.group(2)}.pdf")

    out = []
    seen = set()
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _guess_pdf_from_html(final_url: str, html: str) -> List[str]:
    if not html:
        return []
    cands = []
    base = (final_url or "").split("?", 1)[0]
    for m in re.finditer(r"""(?:href|src)\s*=\s*['"]([^'"]+\.pdf(?:\?[^'"]*)?)['"]""", html, re.I):
        link = m.group(1)
        if link.startswith("//"):
            link = "https:" + link
        elif link.startswith("/"):
            try:
                link = urljoin(base, link)
            except Exception:
                pass
        cands.append(link)
    out, seen = [], set()
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def resolve_pdf_url(oa_url: str, landing_url: str) -> Tuple[str, str]:
    if oa_url and oa_url.lower().startswith(("http://", "https://")) and oa_url.lower().split("?", 1)[0].endswith(".pdf"):
        return oa_url, "oa_pdf_ext"

    final_url, html = _get_final_landing(landing_url or oa_url)

    for cand in _guess_pdf_from_rules(final_url or ""):
        if _is_pdf_url_okay(cand):
            return cand, "rule_pdf"

    for cand in _guess_pdf_from_html(final_url or "", html or ""):
        if _is_pdf_url_okay(cand):
            return cand, "html_pdf"

    return "", "no_pdf"


def download_pdf(url: str, out_path: str, rate: float) -> Tuple[bool, str]:
    if not url:
        return False, "empty_url"
    if not url.lower().startswith(("http://", "https://")):
        return False, "bad_scheme"

    host = urlparse(url).netloc.lower()
    headers = {"User-Agent": "Mozilla/5.0"}
    if "mdpi.com" in host:
        headers["Referer"] = "https://www.mdpi.com/"
    elif "springer.com" in host:
        headers["Referer"] = f"{urlparse(url).scheme}://{host}/"
    elif "sagepub.com" in host or "tandfonline.com" in host or "acm.org" in host or "onlinelibrary.wiley.com" in host:
        headers["Referer"] = f"{urlparse(url).scheme}://{host}/"

    tmp_path = out_path + ".part"
    for i in range(RETRY):
        try:
            with requests.get(url, stream=True, timeout=REQUEST_TIMEOUT, headers=headers) as r:
                ctype = (r.headers.get("Content-Type", "") or "").lower()
                if r.status_code != 200 or not ("pdf" in ctype or ctype == "" or ctype.startswith("application/octet-stream")):
                    time.sleep(1.0)
                    continue
                os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
                with open(tmp_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                os.replace(tmp_path, out_path)
                _sleep_with_rate(rate)
                return True, "ok"
        except requests.RequestException:
            time.sleep(1.5 * (i + 1))
    try:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    except Exception:
        pass
    return False, "failed"


# -------------------- CLI actions --------------------
def run_mine(args):
    query_terms = args.query
    year_from, year_to, max_results, top_k = args.year_from, args.year_to, args.max, args.top
    all_papers = []
    
    # 检查是否搜索非OA出版商
    search_non_oa = getattr(args, 'non_oa', False)
    non_oa_publishers = getattr(args, 'publishers', None)
    
    if search_non_oa:
        print(f"[INFO] 启用非OA出版商搜索模式")
        print(f"[INFO] 使用 CrossRef + Semantic Scholar 搜索非OA出版商论文…")
        non_oa_list = search_non_oa_publishers(
            query_terms, year_from, year_to, max_results, 
            publishers=non_oa_publishers,
            use_crossref=True, 
            use_semantic_scholar=True
        )
        print(f"[INFO] 非OA出版商返回 {len(non_oa_list)} 条")
        all_papers.extend(non_oa_list)
    else:
        print(f"[INFO] 使用 OpenAlex 搜索… 关键词: {query_terms}")
        openalex_list = search_openalex(query_terms, year_from, year_to, max_results)
        print(f"[INFO] OpenAlex 返回 {len(openalex_list)} 条")
        print(f"[INFO] 使用 arXiv 搜索…")
        arxiv_list = search_arxiv(query_terms, year_from, year_to, max_results)
        print(f"[INFO] arXiv 返回 {len(arxiv_list)} 条")
        all_papers.extend(openalex_list + arxiv_list)
    
    uniq = {(p.key()): p for p in all_papers}.values()
    papers = list(uniq)[:top_k]
    print(f"[INFO] 去重后剩余 {len(papers)} 条，写入 CSV: {args.csv}")
    write_csv(papers, args.csv)
    print("[OK] CSV 生成完成。")


def run_download(args):
    df = pd.read_csv(args.csv, keep_default_na=False)
    os.makedirs(args.outdir, exist_ok=True)

    for col in ["pdf_path", "download_status", "download_reason"]:
        if col not in df.columns:
            df[col] = ""

    start_idx = max(1, int(getattr(args, "start", 1)))
    end_idx = int(getattr(args, "end", 999999))
    end_idx = min(len(df), end_idx)
    if end_idx < start_idx:
        print(f"[WARN] 范围为空: start={start_idx}, end={end_idx}, CSV 行数={len(df)}")
        return

    rng = range(start_idx - 1, end_idx)
    pbar = tqdm(rng, desc="Downloading PDFs", unit="paper", total=end_idx - (start_idx - 1))

    ok = fail = skip = 0

    for i in pbar:
        row = df.iloc[i]
        title = str(row.get("title", "") or "")
        year = str(row.get("year", "") or "").strip()
        oa_url = (row.get("oa_url", "") or "").strip()
        landing_url = (row.get("landing_url", "") or "").strip()
        arxiv_id = (str(row.get("arxiv_id", "")) or "").strip()

        # 仅重试失败
        if getattr(args, "retry_failed", False):
            if str(row.get("download_status", "") or "").strip().lower() == "ok":
                skip += 1
                continue

        pdf_url, why = resolve_pdf_url(oa_url, landing_url)
        if not pdf_url:
            df.at[i, "download_status"] = "no_pdf"
            df.at[i, "download_reason"] = why
            df.at[i, "pdf_path"] = ""
            fail += 1
            continue

        safe_name = re.sub(r"[\\/:*?\"<>|]+", "_", (title[:90] or "paper").strip())
        fn = f"{int(row.get('rank', i+1)):06d}_{year}_{safe_name}.pdf".replace(" ", "_")
        out_path = os.path.join(args.outdir, fn)

        if os.path.exists(out_path) and (not getattr(args, "overwrite", False)):
            df.at[i, "download_status"] = "ok"
            df.at[i, "download_reason"] = "exists"
            df.at[i, "pdf_path"] = out_path
            ok += 1
            continue

        success, reason = download_pdf(pdf_url, out_path, float(args.rate))
        if success:
            df.at[i, "download_status"] = "ok"
            df.at[i, "download_reason"] = reason
            df.at[i, "pdf_path"] = out_path
            ok += 1
        else:
            df.at[i, "download_status"] = "fail"
            df.at[i, "download_reason"] = reason
            df.at[i, "pdf_path"] = ""
            fail += 1

    df.to_csv(args.csv, index=False, encoding="utf-8")
    print(f"[OK] 下载完成: ok={ok}, fail={fail}, skip={skip}. CSV 已写回: {args.csv}")


def build_parser():
    p = argparse.ArgumentParser(
        description="科研论文搜索下载工具 - 支持OA和非OA出版商",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 搜索OA论文（默认）
  python %(prog)s mine --query "machine learning" --year-from 2020
  
  # 搜索非OA出版商论文
  python %(prog)s mine --query "deep learning" --non-oa --max 200
  
  # 搜索特定期刊出版商（Elsevier, Springer等）
  python %(prog)s mine --query "computer vision" --non-oa --publishers Elsevier Springer
  
  # 一键搜索并下载
  python %(prog)s oneclick --query "nlp" --outdir ./pdfs

支持的非OA出版商:
  Elsevier, Springer, Wiley, IEEE, ACM, ACS, APS, 
  Nature, Science, Taylor & Francis, SAGE, Oxford, Cambridge
        """
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_mine = sub.add_parser("mine", help="搜索论文并生成CSV")
    p_mine.add_argument("--query", nargs="+", required=True, help="搜索关键词（可多个）")
    p_mine.add_argument("--year-from", type=int, default=None, help="起始年份")
    p_mine.add_argument("--year-to", type=int, default=None, help="截止年份")
    p_mine.add_argument("--max", type=int, default=120, help="每个源最大结果数")
    p_mine.add_argument("--top", type=int, default=600, help="最终保留的最大结果数")
    p_mine.add_argument("--csv", type=str, default="papers_ranked.csv", help="输出CSV文件路径")
    # 非OA出版商搜索选项
    p_mine.add_argument("--non-oa", dest="non_oa", action="store_true", 
                       help="启用非OA出版商搜索模式（使用CrossRef和Semantic Scholar）")
    p_mine.add_argument("--publishers", nargs="+", default=None,
                       help="指定要搜索的出版商（如：Elsevier Springer IEEE）")
    p_mine.add_argument("--list-publishers", dest="list_publishers", action="store_true",
                       help="列出所有支持的非OA出版商")

    p_dl = sub.add_parser("download", help="下载PDF文件")
    p_dl.add_argument("--csv", type=str, required=True, help="输入CSV文件路径")
    p_dl.add_argument("--outdir", type=str, required=True, help="PDF输出目录")
    p_dl.add_argument("--rate", type=float, default=1.0, help="下载速率限制（请求/秒）")
    p_dl.add_argument("--start", type=int, default=1, help="起始行号")
    p_dl.add_argument("--end", type=int, default=999999, help="结束行号")
    p_dl.add_argument("--overwrite", action="store_true", help="覆盖已存在的文件")
    p_dl.add_argument("--retry-failed", dest="retry_failed", action="store_true", 
                     help="仅重试之前失败的下载")

    p_one = sub.add_parser("oneclick", help="搜索并一键下载")
    p_one.add_argument("--query", nargs="+", required=True, help="搜索关键词")
    p_one.add_argument("--year-from", type=int, default=None, help="起始年份")
    p_one.add_argument("--year-to", type=int, default=None, help="截止年份")
    p_one.add_argument("--max", type=int, default=120, help="每个源最大结果数")
    p_one.add_argument("--top", type=int, default=600, help="最终保留的最大结果数")
    p_one.add_argument("--csv", type=str, default="papers_ranked.csv", help="输出CSV文件路径")
    p_one.add_argument("--outdir", type=str, required=True, help="PDF输出目录")
    p_one.add_argument("--rate", type=float, default=1.0, help="下载速率限制")
    p_one.add_argument("--start", type=int, default=1, help="起始行号")
    p_one.add_argument("--end", type=int, default=999999, help="结束行号")
    p_one.add_argument("--overwrite", action="store_true", help="覆盖已存在的文件")
    p_one.add_argument("--retry-failed", dest="retry_failed", action="store_true", 
                      help="仅重试之前失败的下载")
    # 非OA出版商搜索选项
    p_one.add_argument("--non-oa", dest="non_oa", action="store_true",
                      help="启用非OA出版商搜索模式")
    p_one.add_argument("--publishers", nargs="+", default=None,
                      help="指定要搜索的出版商")

    return p


def main():
    args = build_parser().parse_args()
    
    # 处理列出出版商命令
    if getattr(args, 'list_publishers', False):
        print("\n支持的非OA出版商列表：")
        print("=" * 60)
        for pub_name, pub_info in NON_OA_PUBLISHERS.items():
            category_map = {
                "major_publisher": "主要出版商",
                "society": "学术协会",
                "university_press": "大学出版社"
            }
            category = category_map.get(pub_info["category"], pub_info["category"])
            access_map = {
                "open_access": "完全开放获取",
                "hybrid": "混合OA",
                "non_oa": "传统订阅"
            }
            access = access_map.get(pub_info["oa_status"], pub_info["oa_status"])
            print(f"\n  {pub_name}")
            print(f"    类别: {category}")
            print(f"    访问类型: {access}")
            print(f"    域名: {', '.join(pub_info['hosts'][:2])}")
        print("\n" + "=" * 60)
        print("\n使用示例:")
        print('  python open_oa_paper_tool_patched.py mine --query "AI" --non-oa --publishers Elsevier Springer')
        return
    
    if args.cmd == "mine":
        run_mine(args)
    elif args.cmd == "download":
        run_download(args)
    elif args.cmd == "oneclick":
        run_mine(args)
        run_download(args)
    else:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
