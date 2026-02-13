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

    def key(self) -> Tuple[str, str, str]:
        return (_norm_title(self.title), (self.doi or "").lower(), (self.arxiv_id or "").lower())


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


def write_csv(papers: List[Paper], csv_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)) or ".", exist_ok=True)
    rows = []
    for i, p in enumerate(papers, 1):
        oa_host = urlparse(p.oa_url or p.landing_url or "").netloc
        row = [
            i, p.title, p.authors, p.year or "", p.venue, p.doi, p.arxiv_id, p.source,
            p.is_oa, p.license, p.oa_url, oa_host, p.landing_url,
            p.has_code, p.code_url, p.has_diagram, p.keywords_hit, p.note,
            p.pdf_path, p.download_status, p.download_reason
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
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    p_mine = sub.add_parser("mine")
    p_mine.add_argument("--query", nargs="+", required=True)
    p_mine.add_argument("--year-from", type=int, default=None)
    p_mine.add_argument("--year-to", type=int, default=None)
    p_mine.add_argument("--max", type=int, default=120)
    p_mine.add_argument("--top", type=int, default=600)
    p_mine.add_argument("--csv", type=str, default="papers_ranked.csv")

    p_dl = sub.add_parser("download")
    p_dl.add_argument("--csv", type=str, required=True)
    p_dl.add_argument("--outdir", type=str, required=True)
    p_dl.add_argument("--rate", type=float, default=1.0)
    p_dl.add_argument("--start", type=int, default=1)
    p_dl.add_argument("--end", type=int, default=999999)
    p_dl.add_argument("--overwrite", action="store_true")
    p_dl.add_argument("--retry-failed", dest="retry_failed", action="store_true")

    p_one = sub.add_parser("oneclick")
    p_one.add_argument("--query", nargs="+", required=True)
    p_one.add_argument("--year-from", type=int, default=None)
    p_one.add_argument("--year-to", type=int, default=None)
    p_one.add_argument("--max", type=int, default=120)
    p_one.add_argument("--top", type=int, default=600)
    p_one.add_argument("--csv", type=str, default="papers_ranked.csv")
    p_one.add_argument("--outdir", type=str, required=True)
    p_one.add_argument("--rate", type=float, default=1.0)
    p_one.add_argument("--start", type=int, default=1)
    p_one.add_argument("--end", type=int, default=999999)
    p_one.add_argument("--overwrite", action="store_true")
    p_one.add_argument("--retry-failed", dest="retry_failed", action="store_true")

    return p


def main():
    args = build_parser().parse_args()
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
