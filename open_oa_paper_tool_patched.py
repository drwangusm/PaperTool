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
from urllib.parse import urlparse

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
]

PUBLISHER_HINTS = [
    "springer","nature","ieee","sciencedirect","wiley","acs","acm",
    "frontiersin","mdpi","royalsociety","oup","cambridge","tandfonline"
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
            title=title, authors=authors, year=year, venue="arXiv", doi="", arxiv_id=arxiv_id,
            source="arxiv", is_oa=1, license=license_, oa_url=oa_url, landing_url=landing_url,
            has_code=0, code_url="", has_diagram=0, keywords_hit="", note=""
        ))
    return papers

def pick_oa_location(locations: list) -> tuple[str, str]:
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
    q = " ".join(query_terms)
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
            venue = (w.get("host_venue") or {}).get("display_name") or ""
            doi = (w.get("doi") or "").replace("https://doi.org/", "")
            is_oa = 1 if w.get("is_oa") else 0
            license_ = (w.get("best_oa_location") or {}).get("license") or ""
            oa_url, landing_url = pick_oa_location(w.get("locations") or [])
            if not oa_url:
                oa_url = (w.get("best_oa_location") or {}).get("url_for_pdf") or ""
            if not landing_url:
                landing_url = (w.get("primary_location") or {}).get("landing_page_url") or ""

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
                title=title, authors=authors, year=year, venue=venue, doi=doi, arxiv_id=arxiv_id,
                source="openalex", is_oa=is_oa, license=license_, oa_url=oa_url or "",
                landing_url=landing_url or "", has_code=1 if code_url else 0, code_url=code_url or "",
                has_diagram=0, keywords_hit="", note=""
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
        row = [i, p.title, p.authors, p.year or "", p.venue, p.doi, p.arxiv_id, p.source,
               p.is_oa, p.license, p.oa_url, oa_host, p.landing_url,
               p.has_code, p.code_url, p.has_diagram, p.keywords_hit, p.note]
        rows.append(row)
    with open(csv_path, "w", newline='', encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(rows)



import re
from urllib.parse import urlparse, urljoin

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


def _get_final_landing(landing_url: str) -> tuple[str, str]:

    if not landing_url:
        return "", ""
    try:
        r = requests.get(landing_url, allow_redirects=True, timeout=REQUEST_TIMEOUT,
                         headers={"User-Agent": "Mozilla/5.0"})
        return (r.url or landing_url), (r.text or "")
    except requests.RequestException:
        return "", ""


def _guess_pdf_from_rules(final_url: str) -> list[str]:

    if not final_url:
        return []
    u = urlparse(final_url)
    host = u.netloc.lower()
    path = (u.path or "")
    cands = []

    # ACL
    if "aclanthology.org" in host:
        cands.append(final_url if final_url.lower().endswith(".pdf") else final_url.rstrip("/") + ".pdf")

    # PMLR
    if "proceedings.mlr.press" in host and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")

    # CVF (CVPR/ICCV/ECCV)
    if ("openaccess.thecvf.com" in host or host.endswith("cvf.com")) and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")

    # JMLR
    if "jmlr.org" in host and path.endswith(".html"):
        cands.append(final_url[:-5] + ".pdf")

    # MDPI
    if "mdpi.com" in host and not final_url.lower().endswith(".pdf"):
        cands.append(final_url.rstrip("/") + ".pdf")

    # Springer
    if "springer.com" in host and "/article/" in path:
        doi = path.split("/article/")[-1]
        cands.append(urljoin(f"{u.scheme}://{u.netloc}", f"/content/pdf/{doi}.pdf"))

    # SAGE
    if "sagepub.com" in host and "/doi/" in path:
        cands.append(final_url.replace("/doi/", "/doi/pdf/"))

    # Wiley
    if ("wiley.com" in host or "onlinelibrary.wiley.com" in host) and "/doi/" in path:
        cands.append(final_url.replace("/doi/abs/", "/doi/pdf/").replace("/doi/full/", "/doi/pdf/"))

    # Taylor & Francis
    if "tandfonline.com" in host and "/doi/" in path:
        cands.append(final_url.replace("/doi/full/", "/doi/pdf/"))

    # ACM
    if "acm.org" in host and "/doi/" in path and "/pdf/" not in path:
        cands.append(final_url.replace("/doi/", "/doi/pdf/"))

    # Nature
    if "nature.com" in host and "/articles/" in path and not final_url.lower().endswith(".pdf"):
        cands.append(final_url.rstrip("/") + ".pdf")

    # IEEE（不一定都可）
    if "ieeexplore.ieee.org" in host:
        m = re.search(r"arnumber=(\d+)", final_url) or re.search(r"/document/(\d+)", path)
        if m:
            aid = m.group(1)
            cands.append(f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber={aid}")

    # arXiv
    if "arxiv.org" in host:
        m = re.search(r"arxiv\.org/(abs|pdf)/([\w\.\-]+)", final_url, re.I)
        if m:
            cands.append(f"https://arxiv.org/pdf/{m.group(2)}.pdf")

    # 去重
    out = []
    seen = set()
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _guess_pdf_from_html(final_url: str, html: str) -> list[str]:
    """从 HTML 正则提取 .pdf 直链候选。"""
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
    # 去重
    out, seen = [], set()
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def resolve_pdf_url(oa_url: str, landing_url: str) -> tuple[str, str]:
    """
    返回 (pdf_url, why)：
    - 已有 oa_url 且以 .pdf 结尾 → 直接返回
    - 否则跟随 landing_url（或 oa_url）→ 规则改写 → HTML 兜底
    """
    # 直接可用的 pdf
    if oa_url and oa_url.lower().startswith(("http://", "https://")) and oa_url.lower().split("?")[0].endswith(".pdf"):
        return oa_url, "oa_pdf_ext"

    # 追跳到最终落地页
    final_url, html = _get_final_landing(landing_url or oa_url)

    # 规则改写
    for cand in _guess_pdf_from_rules(final_url or ""):
        if _is_pdf_url_okay(cand):
            return cand, "rule_pdf"

    # HTML 兜底
    for cand in _guess_pdf_from_html(final_url or "", html or ""):
        if _is_pdf_url_okay(cand):
            return cand, "html_pdf"

    return "", "no_pdf"



def download_pdf(url: str, out_path: str, rate: float) -> Tuple[bool, str]:
    if not url:
        return False, "empty_url"
    if not url.lower().startswith(("http://", "https://")):
        return False, "bad_scheme"

    # 针对部分站点加 Referer，绕过 403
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
    # 1) 读取 CSV（防止空值被 NaN 污染）
    df = pd.read_csv(args.csv, keep_default_na=False)
    os.makedirs(args.outdir, exist_ok=True)

    # 2) 计算下载范围与进度条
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
        authors = str(row.get("authors", "") or "")
        year = str(row.get("year", "") or "").strip()
        oa_url = (row.get("oa_url", "") or "").strip()
        landing_url = (row.get("landing_url", "") or "").strip()
        arxiv_id = (str(row.get("arxiv_id", "")) or "").strip()

        # 3) 智能解析 PDF 直链（含规则、HTML 兜底）
        pdf_url, why = resolve_pdf_url(oa_url, landing_url)

        # 4) 还没有的话，用 arXiv 回退
        if (not pdf_url) and re.match(r"^\d{4}\.\d{4,5}(v\d+)?$", arxiv_id):
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
            why = "arxiv_fallback"

        # 5) 组织输出路径（按年份分文件夹，且避免非法字符）
        first_author = authors.split(",")[0].strip() if authors else "unknown"
        safe_author = re.sub(r"[\\/:*?\"<>|]+", "_", first_author) or "unknown"
        safe_title = re.sub(r"[\\/:*?\"<>|]+", "_", title)[:80] or "untitled"
        subdir = year if year and year.lower() != "nan" else "unknown"
        out_dir = os.path.join(args.outdir, subdir)
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"{safe_author}_{safe_title}.pdf")

        print(f"📘 正在下载: {title[:80]}  [{why or 'raw'}]")

        # 5.1) 如果无直链，算作跳过（不是失败）
        if not pdf_url:
            skip += 1
            print(f"[SKIP] 未解析到 PDF 直链: {title[:80]}\n")
            continue

        # 5.2) 已存在且不覆盖 -> 跳过
        if os.path.exists(out_path) and not getattr(args, "overwrite", False):
            skip += 1
            print(f"[SKIP] 已存在: {out_path}\n")
            continue

        # 5.3) 同名冲突处理（仅当不覆盖且文件已存在时）
        if os.path.exists(out_path) and not getattr(args, "overwrite", False):
            base, ext = os.path.splitext(out_path)
            k = 1
            while os.path.exists(f"{base}({k}){ext}"):
                k += 1
            out_path = f"{base}({k}){ext}"

        # 6) 执行下载
        status, note = download_pdf(pdf_url, out_path, getattr(args, "rate", DEFAULT_RATE))

        if status:
            ok += 1
            print(f"[OK] 保存到: {out_path}\n")
        else:
            fail += 1
            print(f"[FAIL] {title[:80]} | {note}\n")

    print(f"[SUMMARY] 成功 {ok} | 跳过 {skip} | 失败 {fail} | 共 {end_idx - (start_idx - 1)} 篇 | 目录 {args.outdir}")



def run_oneclick(args):
    run_mine(args)
    run_download(args)
    print("[OK] 一步到位：检索 + 下载完成。")

def normalize_venue(v: str) -> str:
    """
    归一化 venue 名称：
    例如：
        'CVPR 2024'
        'IEEE CVPR'
        'Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)'
    都统一为：
        'CVPR'
    """

    import re

    if not v:
        return "unknown"

    original = v.strip()
    s = original.lower()

    # ----------------------------
    # 1️⃣ 删除年份
    # ----------------------------
    s = re.sub(r"\b(19|20)\d{2}\b", " ", s)   # 4位年份
    s = re.sub(r"\b'\d{2}\b", " ", s)        # '24 这种
    s = re.sub(r"\s+", " ", s).strip()

    # ----------------------------
    # 2️⃣ 优先识别括号里的缩写 (CVPR) (ICCV) ...
    # ----------------------------
    m = re.search(r"\((cvpr|iccv|eccv|neurips|nips|iclr|icml|acl|emnlp|naacl|coling|aaai|ijcai)\)", original.lower())
    if m:
        key = m.group(1)
        if key == "nips":
            return "NeurIPS"
        return key.upper()

    # ----------------------------
    # 3️⃣ 常见顶会/期刊映射
    #    按长度排序，避免 NAACL 被 ACL 误匹配
    # ----------------------------
    mapping = [
        ("neurips", "NeurIPS"),
        ("nips", "NeurIPS"),
        ("naacl", "NAACL"),
        ("emnlp", "EMNLP"),
        ("coling", "COLING"),
        ("iclr", "ICLR"),
        ("icml", "ICML"),
        ("cvpr", "CVPR"),
        ("iccv", "ICCV"),
        ("eccv", "ECCV"),
        ("aaai", "AAAI"),
        ("ijcai", "IJCAI"),
        ("tpami", "TPAMI"),
        ("t-pami", "TPAMI"),
        ("pami", "TPAMI"),
        ("ijcv", "IJCV"),
        ("jmlr", "JMLR"),
        ("acl", "ACL"),
    ]

    for key, norm in mapping:
        if re.search(rf"\b{re.escape(key)}\b", s):
            return norm

    # ----------------------------
    # 4️⃣ 去掉噪声词（保留可读性）
    # ----------------------------
    noise_words = [
        "proceedings of", "proceeding of", "the",
        "international", "conference", "symposium",
        "workshop", "annual",
        "ieee", "acm", "cvf",
        "journal", "transactions", "letters",
        "on", "and"
    ]

    for w in noise_words:
        s = re.sub(rf"\b{re.escape(w)}\b", " ", s)

    s = re.sub(r"\s+", " ", s).strip()

    if not s:
        return "unknown"

    # 首字母大写返回
    return s.title()

def run_stats(args):
    """按 CSV 字段做分类统计（重点：venue 维度），输出 JSON + 多个 CSV。

    输出：
      - <outdir>/stats_summary.json
      - <outdir>/venues_top.csv
      - <outdir>/oa_host_top.csv
      - <outdir>/years.csv
      - <outdir>/sources.csv
      - <outdir>/licenses_top.csv
      - <outdir>/is_oa.csv
      - <outdir>/has_code.csv
      - <outdir>/source_x_has_code.csv
      - <outdir>/year_x_has_code.csv
    """
    import json
    import pandas as pd

    df = pd.read_csv(args.csv, keep_default_na=False)

    def _norm_cell(x: object) -> str:
        s = str(x).strip()
        if s in ("", "nan", "None", "null"):
            return "unknown"
        return s

    # 统一关键字段的空值表示
    for col in ("year", "venue", "oa_host", "source", "license", "is_oa", "has_code"):
        if col in df.columns:
            df[col] = df[col].map(_norm_cell)

    # venue 归一化：新增一列 venue_norm
    if "venue" in df.columns:
        df["venue_norm"] = df["venue"].map(lambda x: normalize_venue(str(x)))
    else:
        df["venue_norm"] = "unknown"

    os.makedirs(args.outdir, exist_ok=True)

    def top_counts(col: str, topn: int) -> list[dict]:
        if col not in df.columns:
            return []
        vc = df[col].astype(str).value_counts(dropna=False).head(topn)
        return [{"key": str(k), "count": int(v)} for k, v in vc.items()]

    summary = {
        "total": int(len(df)),
        "years": top_counts("year", 2000),
        "sources": top_counts("source", 50),
        # 核心：venue 维度
        "venues_top": top_counts("venue_norm", args.topn),
        "oa_host_top": top_counts("oa_host", args.topn),
        "licenses_top": top_counts("license", args.topn),
        "is_oa": top_counts("is_oa", 10),
        "has_code": top_counts("has_code", 10),
    }

    cross = {}
    if "source" in df.columns and "has_code" in df.columns:
        cross["source_x_has_code"] = (
            pd.crosstab(df["source"], df["has_code"]).reset_index().to_dict(orient="records")
        )
    if "year" in df.columns and "has_code" in df.columns:
        # year 可能不是数值，按字符串统计即可
        cross["year_x_has_code"] = (
            pd.crosstab(df["year"], df["has_code"]).reset_index().to_dict(orient="records")
        )

    # 写 JSON
    json_path = os.path.join(args.outdir, "stats_summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "cross": cross}, f, ensure_ascii=False, indent=2)

    # 写 CSV（utf-8-sig 方便 Excel 直接打开）
    def _write_csv(name: str, items: list[dict]):
        if not items:
            return
        pd.DataFrame(items).to_csv(
            os.path.join(args.outdir, f"{name}.csv"),
            index=False,
            encoding="utf-8-sig",
        )

    _write_csv("years", summary["years"])
    _write_csv("sources", summary["sources"])
    _write_csv("venues_top", summary["venues_top"])  # 这里仍叫 venues_top.csv，但内容是 venue_norm 的统计
    _write_csv("oa_host_top", summary["oa_host_top"])
    _write_csv("licenses_top", summary["licenses_top"])
    _write_csv("is_oa", summary["is_oa"])
    _write_csv("has_code", summary["has_code"])
    for k, v in cross.items():
        _write_csv(k, v)

    # 控制台摘要（GUI 日志里会显示）
    print(f"[STATS] total={summary['total']}")
    if summary["venues_top"]:
        print("[STATS] Top-venue:")
        for x in summary["venues_top"][: min(10, len(summary["venues_top"]))]:
            print(f"  - {x['key']}: {x['count']}")
    if summary["oa_host_top"]:
        print("[STATS] Top-host:")
        for x in summary["oa_host_top"][: min(10, len(summary["oa_host_top"]))]:
            print(f"  - {x['key']}: {x['count']}")
    print(f"[OK] stats saved to: {args.outdir}")

def main():
    p = argparse.ArgumentParser(description="Open OA Paper Tool (简洁稳定版)")
    sub = p.add_subparsers(dest="cmd", required=True)

    # mine
    pm = sub.add_parser("mine")
    pm.add_argument("--query", nargs="+", required=True)
    pm.add_argument("--year-from", type=int)
    pm.add_argument("--year-to", type=int)
    pm.add_argument("--max", type=int, default=120)
    pm.add_argument("--top", type=int, default=60)
    pm.add_argument("--csv", default="papers_ranked.csv")
    pm.add_argument("--must-github", action="store_true", help="仅保留带 GitHub 代码")
    pm.set_defaults(func=run_mine)

    # download
    pdn = sub.add_parser("download")
    pdn.add_argument("--csv", required=True)
    pdn.add_argument("--outdir", default="pdfs")
    pdn.add_argument("--start", type=int, default=1)
    pdn.add_argument("--end", type=int, default=999999)
    pdn.add_argument("--rate", type=float, default=DEFAULT_RATE)
    pdn.add_argument("--overwrite", action="store_true", help="若已存在同名文件则覆盖")  # ← 新增
    pdn.set_defaults(func=run_download)

    # oneclick
    poc = sub.add_parser("oneclick")
    poc.add_argument("--query", nargs="+", required=True)
    poc.add_argument("--year-from", type=int)
    poc.add_argument("--year-to", type=int)
    poc.add_argument("--max", type=int, default=120)
    poc.add_argument("--top", type=int, default=60)
    poc.add_argument("--csv", default="papers_ranked.csv")
    poc.add_argument("--outdir", default="pdfs")
    poc.add_argument("--rate", type=float, default=DEFAULT_RATE)
    poc.add_argument("--start", type=int, default=1)
    poc.add_argument("--end", type=int, default=999999)
    poc.add_argument("--overwrite", action="store_true", help="若已存在同名文件则覆盖")
    poc.add_argument("--must-github", action="store_true", help="仅保留带 GitHub 代码")
    poc.set_defaults(func=run_oneclick)

    # stats
    ps = sub.add_parser("stats")
    ps.add_argument("--csv", required=True)
    ps.add_argument("--outdir", default="stats")
    ps.add_argument("--topn", type=int, default=20, help="Top-N（如 Top venue/host/license）")
    ps.set_defaults(func=run_stats)

    args = p.parse_args()
    args.func(args)

if __name__ == "__main__":
    main()
