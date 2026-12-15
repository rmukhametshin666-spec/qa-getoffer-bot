"""
Scrapers for 9 public QA job sources (zero auth, zero external dependencies):
  1. HH.ru RSS
  2. Habr Career RSS
  3. GetMatch JSON API
  4. GeekJob JSON API
  5. Cofinder JSON API
  6. OfferClaw JSON API
  7. Public Telegram QA channels (t.me/s/<channel>)
  8. Remotive JSON API
  9. Jobicy JSON API
"""

import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def http_get(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 15) -> bytes:
    req_headers = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json, application/xml, text/html, */*",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def clean_html(text: Optional[str]) -> str:
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>|</div>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def clean_one_line(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", clean_html(text)).strip()


def parse_hh_rss_desc(desc_html: str) -> Tuple[str, str, str]:
    text = clean_one_line(desc_html)
    company = "Компания не указана"
    region = "Удалённо / см. вакансию"
    salary = "не указана"

    m_comp = re.search(r"Вакансия компании:\s*(.+?)(?:\s+Создана:|\s+Регион:|$)", text)
    if m_comp:
        company = m_comp.group(1).strip()
    m_reg = re.search(r"Регион:\s*(.+?)(?:\s+Предполагаемый уровень|$)", text)
    if m_reg:
        region = m_reg.group(1).strip()
    m_sal = re.search(r"Предполагаемый уровень месячного дохода:\s*(.+)$", text)
    if m_sal:
        salary = m_sal.group(1).strip()
    return company, region, salary


def fetch_hh_vacancies(cfg: dict) -> List[dict]:
    hh_cfg = cfg.get("hh_rss", {})
    if not hh_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    for q in hh_cfg.get("queries", []):
        params = q.get("params", {})
        url = "https://hh.ru/search/vacancy/rss?" + urllib.parse.urlencode(params)
        try:
            raw = http_get(
                url,
                headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
            )
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"[WARN] HH RSS '{q.get('label')}' failed: {exc}", file=sys.stderr)
            continue

        for item in root.findall("./channel/item"):
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link).strip()
            m_id = re.search(r"/vacancy/(\d+)", link)
            vid = m_id.group(1) if m_id else guid
            if not vid or vid in found:
                continue
            title = (item.findtext("title") or "").strip()
            desc = item.findtext("description") or ""
            pub = (item.findtext("pubDate") or "").strip()
            company, region, salary = parse_hh_rss_desc(desc)
            sched_suffix = " · Удалённо" if params.get("schedule") == "remote" else ""
            found[vid] = {
                "source": "hh",
                "source_label": q.get("label", "HH.ru"),
                "id": vid,
                "title": title,
                "company": company,
                "location": f"{region}{sched_suffix}",
                "salary": salary,
                "experience": q.get("experience_label", "см. вакансию"),
                "snippet": "",
                "url": link,
                "published_at": pub,
            }
        time.sleep(0.35)
    return list(found.values())


def fetch_habr_vacancies(cfg: dict) -> List[dict]:
    habr_cfg = cfg.get("habr", {})
    if not habr_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    for rss_url in habr_cfg.get("rss_urls", []):
        try:
            raw = http_get(rss_url)
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f"[WARN] Habr RSS failed ({rss_url}): {exc}", file=sys.stderr)
            continue

        for item in root.findall("./channel/item"):
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link).strip()
            title = (item.findtext("title") or "").strip()
            desc = clean_one_line(item.findtext("description"))
            pub = (item.findtext("pubDate") or "").strip()
            if not guid or guid in found:
                continue
            company = "Habr Career"
            m = re.search(r"\bв\s+(.+)$", title)
            if m:
                company = m.group(1).strip()
            found[guid] = {
                "source": "habr",
                "source_label": "Habr Career",
                "id": guid,
                "title": title,
                "company": company,
                "location": "Habr Career (см. вакансию)",
                "salary": "см. в описании",
                "experience": "Junior / Middle",
                "snippet": desc[:400],
                "url": link,
                "published_at": pub,
            }
        time.sleep(0.25)
    return list(found.values())


def fetch_getmatch_vacancies(cfg: dict) -> List[dict]:
    gm_cfg = cfg.get("getmatch", {})
    if not gm_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    for url in gm_cfg.get("urls", []):
        try:
            data = json.loads(
                http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
            )
        except Exception as exc:
            print(f"[WARN] GetMatch failed ({url}): {exc}", file=sys.stderr)
            continue

        for o in data.get("offers", []):
            if not o.get("is_active", True):
                continue
            oid = str(o.get("id", ""))
            if not oid or oid in found:
                continue
            company = (o.get("company") or {}).get("name") or "Компания на GetMatch"
            locs = [
                l.get("name", "")
                for l in (o.get("locations") or [])
                if isinstance(l, dict) and l.get("name")
            ]
            remote_txt = "Удалённо" if o.get("remote_options") else ""
            loc_str = (
                " · ".join(p for p in [", ".join(locs[:2]), remote_txt] if p)
                or "Удалённо / РФ"
            )
            sal = o.get("salary_description") or "не указана"
            desc = clean_one_line(o.get("offer_description"))
            found[oid] = {
                "source": "getmatch",
                "source_label": "GetMatch",
                "id": oid,
                "title": (o.get("position") or "").strip(),
                "company": company,
                "location": loc_str,
                "salary": sal,
                "experience": "см. вакансию",
                "snippet": desc[:400],
                "url": f"https://getmatch.ru/vacancies/{oid}",
                "published_at": o.get("published_at", ""),
            }
        time.sleep(0.3)
    return list(found.values())


def fetch_geekjob_vacancies(cfg: dict) -> List[dict]:
    gj_cfg = cfg.get("geekjob", {})
    if not gj_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    for url in gj_cfg.get("urls", []):
        try:
            data = json.loads(
                http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
            )
        except Exception as exc:
            print(f"[WARN] GeekJob failed ({url}): {exc}", file=sys.stderr)
            continue

        for item in data.get("data", []):
            vid = str(item.get("id", ""))
            if not vid or vid in found:
                continue
            company = (item.get("company") or {}).get("name") or "GeekJob"
            city = item.get("city") or item.get("country") or ""
            jf = item.get("jobFormat") or {}
            remote_txt = (
                "Удалённо"
                if jf.get("remote")
                else ("Офис/Гибрид" if jf.get("inhouse") else "")
            )
            loc_str = " · ".join(p for p in [city, remote_txt] if p) or "см. вакансию"
            sal = (item.get("salary") or "").strip() or "не указана"
            found[vid] = {
                "source": "geekjob",
                "source_label": "GeekJob",
                "id": vid,
                "title": (item.get("position") or "").strip(),
                "company": company,
                "location": loc_str,
                "salary": sal,
                "experience": "см. вакансию",
                "snippet": "",
                "url": f"https://geekjob.ru/vacancy/{vid}",
                "published_at": str(item.get("sortOrder", "")),
            }
        time.sleep(0.3)
    return list(found.values())


def fetch_tg_channel_vacancies(cfg: dict) -> List[dict]:
    tg_cfg = cfg.get("telegram_channels", {})
    if not tg_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    text_re = re.compile(
        r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S
    )

    for ch in tg_cfg.get("channels", []):
        url = f"https://t.me/s/{ch}"
        try:
            body = http_get(url).decode("utf-8", errors="ignore")
        except Exception as exc:
            print(f"[WARN] TG channel @{ch} failed: {exc}", file=sys.stderr)
            continue

        blocks = body.split('class="tgme_widget_message_wrap')
        for blk in blocks[1:]:
            m_post = re.search(r'data-post="([^"]+)"', blk)
            m_txt = text_re.search(blk)
            m_time = re.search(r'<time[^>]+datetime="([^"]+)"', blk)
            if not m_post or not m_txt:
                continue
            post_id = m_post.group(1).strip()
            if post_id in found:
                continue
            raw_text = clean_html(m_txt.group(1))
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            if not lines:
                continue
            title = lines[0]
            for ln in lines[:3]:
                if len(re.sub(r"[#@\W_]+", "", ln)) >= 4 and not ln.startswith("#"):
                    title = ln
                    break
            title = title[:120]
            full_text = " ".join(lines)
            m_sal = re.search(
                r"(?:зп|зарплата|доход|вилка|от)\s*[:—-]?\s*[\d\s]{3,12}(?:₽|руб|р\.|\$|€|k|к|тыс)",
                full_text,
                re.I,
            )
            salary = m_sal.group(0).strip() if m_sal else "см. в посте"
            is_remote = any(
                w in full_text.lower() for w in ("удален", "удалён", "remote")
            )
            loc_str = f"TG @{ch}" + (" · Удалённо" if is_remote else "")
            found[post_id] = {
                "source": "tg",
                "source_label": f"TG @{ch}",
                "id": post_id,
                "title": title,
                "company": f"Канал @{ch}",
                "location": loc_str,
                "salary": salary,
                "experience": "см. в посте",
                "snippet": full_text[:400],
                "url": f"https://t.me/{post_id}",
                "published_at": m_time.group(1) if m_time else "",
            }
        time.sleep(0.25)
    return list(found.values())


def fetch_remotive_vacancies(cfg: dict) -> List[dict]:
    rm_cfg = cfg.get("remotive", {})
    if not rm_cfg.get("enabled", True):
        return []
    url = rm_cfg.get("url", "")
    if not url:
        return []
    try:
        data = json.loads(
            http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
        )
    except Exception as exc:
        print(f"[WARN] Remotive failed: {exc}", file=sys.stderr)
        return []

    out = []
    for job in data.get("jobs", []):
        jid = str(job.get("id", ""))
        if not jid:
            continue
        loc = (job.get("candidate_required_location") or "Worldwide").strip()
        out.append(
            {
                "source": "remotive",
                "source_label": "Remotive · Remote",
                "id": jid,
                "title": (job.get("title") or "").strip(),
                "company": (job.get("company_name") or "Remotive").strip(),
                "location": f"Remote · {loc}",
                "salary": (job.get("salary") or "").strip() or "не указана",
                "experience": "см. вакансию",
                "snippet": clean_one_line(job.get("description"))[:350],
                "url": job.get("url", ""),
                "published_at": job.get("publication_date", ""),
            }
        )
    return out


def fetch_jobicy_vacancies(cfg: dict) -> List[dict]:
    jb_cfg = cfg.get("jobicy", {})
    if not jb_cfg.get("enabled", True):
        return []
    url = jb_cfg.get("url", "")
    if not url:
        return []
    try:
        data = json.loads(
            http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
        )
    except Exception as exc:
        print(f"[WARN] Jobicy failed: {exc}", file=sys.stderr)
        return []

    out = []
    for job in data.get("jobs", []):
        jid = str(job.get("id", ""))
        if not jid:
            continue
        geo = (job.get("jobGeo") or "Worldwide").strip()
        level = (job.get("jobLevel") or "Any").strip()
        out.append(
            {
                "source": "jobicy",
                "source_label": "Jobicy · Remote",
                "id": jid,
                "title": html.unescape((job.get("jobTitle") or "").strip()),
                "company": html.unescape((job.get("companyName") or "Jobicy").strip()),
                "location": f"Remote · {geo}",
                "salary": "см. вакансию",
                "experience": level,
                "snippet": clean_one_line(job.get("jobExcerpt"))[:350],
                "url": job.get("url", ""),
                "published_at": job.get("pubDate", ""),
            }
        )
    return out


def fetch_cofinder_vacancies(cfg: dict) -> List[dict]:
    cf_cfg = cfg.get("cofinder", {})
    if not cf_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    wf_labels = {
        "remote": "Удалённо",
        "hybrid": "Гибрид",
        "office": "Офис",
    }
    for url in cf_cfg.get("urls", []):
        try:
            data = json.loads(
                http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
            )
        except Exception as exc:
            print(f"[WARN] Cofinder failed ({url}): {exc}", file=sys.stderr)
            continue

        for item in data.get("items", []):
            vid = str(item.get("id", "")).strip()
            if not vid or vid in found:
                continue
            title = (item.get("title") or "").strip()
            if not title:
                continue
            company = (item.get("company_name") or "Cofinder").strip()
            loc_raw = (item.get("location") or "").strip()
            wf_raw = str(item.get("work_format") or "").strip().lower()
            wf_txt = wf_labels.get(wf_raw, "")
            if item.get("is_remote") and "удален" not in wf_txt.lower() and "удалён" not in wf_txt.lower():
                wf_txt = "Удалённо"
            loc_parts = [p for p in [loc_raw, wf_txt] if p]
            loc_str = " · ".join(dict.fromkeys(loc_parts)) or "см. вакансию"

            sal = (item.get("salary") or "").strip() if isinstance(item.get("salary"), str) else ""
            if not sal:
                smin = item.get("salary_min")
                smax = item.get("salary_max")
                if smin and smax:
                    sal = f"{smin} – {smax} ₽"
                elif smin:
                    sal = f"от {smin} ₽"
                elif smax:
                    sal = f"до {smax} ₽"
                else:
                    sal = "не указана"

            exp = (item.get("experience_level") or "").strip() or "см. вакансию"

            desc_parts: List[str] = []
            if item.get("description"):
                desc_parts.append(str(item["description"]))
            reqs = item.get("requirements")
            if isinstance(reqs, list):
                desc_parts.append(" ".join(str(x) for x in reqs if x))
            elif isinstance(reqs, str) and reqs.strip():
                desc_parts.append(reqs)
            snippet = clean_one_line(" ".join(desc_parts))[:400]

            vac_url = (item.get("url") or "").strip() or f"https://cofinder.ru/vacancy/{vid}"
            found[vid] = {
                "source": "cofinder",
                "source_label": "Cofinder",
                "id": vid,
                "title": title,
                "company": company,
                "location": loc_str,
                "salary": sal,
                "experience": exp,
                "snippet": snippet,
                "url": vac_url,
                "published_at": str(item.get("found_at") or ""),
            }
        time.sleep(0.3)
    return list(found.values())


def fetch_offerclaw_vacancies(cfg: dict) -> List[dict]:
    oc_cfg = cfg.get("offerclaw", {})
    if not oc_cfg.get("enabled", True):
        return []

    found: Dict[str, dict] = {}
    for url in oc_cfg.get("urls", []):
        try:
            data = json.loads(
                http_get(url, headers={"Accept": "application/json"}).decode("utf-8")
            )
        except Exception as exc:
            print(f"[WARN] OfferClaw failed ({url}): {exc}", file=sys.stderr)
            continue

        for item in data.get("vacancies", []):
            status = str(item.get("status") or "active").strip().lower()
            if status and status != "active":
                continue
            vid = str(item.get("id") or item.get("slug") or "").strip()
            if not vid or vid in found:
                continue
            title = (item.get("title") or "").strip()
            if not title:
                continue
            company = (item.get("company") or "OfferClaw").strip()

            cities = [str(c).strip() for c in (item.get("cities") or []) if c]
            countries = [str(c).strip() for c in (item.get("countries") or []) if c]
            loc_single = (item.get("location") or "").strip()
            work_formats = [str(w).strip() for w in (item.get("workFormat") or []) if w]
            geo_txt = ", ".join(cities[:2] or countries[:2]) or loc_single
            wf_txt = ", ".join(work_formats[:2])
            loc_str = " · ".join(p for p in [geo_txt, wf_txt] if p) or "см. вакансию"

            sal = (item.get("salary_raw") or "").strip() or "не указана"

            grades = [
                str(g).strip()
                for g in (item.get("grade") or [])
                if g and str(g).strip().lower() != "без грейда"
            ]
            exp = ", ".join(grades) if grades else "см. вакансию"

            desc = clean_one_line(item.get("description"))
            tags = [str(t).strip() for t in (item.get("tags") or []) if t]
            if desc:
                snippet = desc[:400]
            elif tags:
                snippet = "Теги: " + ", ".join(tags[:12])
            else:
                snippet = ""

            slug = (item.get("slug") or "").strip()
            vac_url = (item.get("url") or "").strip() or (
                f"https://offerclaw.app/vacancy/{slug}" if slug else "https://offerclaw.app"
            )
            found[vid] = {
                "source": "offerclaw",
                "source_label": "OfferClaw",
                "id": vid,
                "title": title,
                "company": company,
                "location": loc_str,
                "salary": sal,
                "experience": exp,
                "snippet": snippet[:400],
                "url": vac_url,
                "published_at": str(item.get("posted_at") or ""),
            }
        time.sleep(0.3)
    return list(found.values())


def fetch_all_sources(cfg: dict) -> Tuple[List[dict], Dict[str, int]]:
    fetchers = [
        ("hh", fetch_hh_vacancies),
        ("habr", fetch_habr_vacancies),
        ("getmatch", fetch_getmatch_vacancies),
        ("geekjob", fetch_geekjob_vacancies),
        ("cofinder", fetch_cofinder_vacancies),
        ("offerclaw", fetch_offerclaw_vacancies),
        ("tg", fetch_tg_channel_vacancies),
        ("remotive", fetch_remotive_vacancies),
        ("jobicy", fetch_jobicy_vacancies),
    ]
    all_items: List[dict] = []
    counts: Dict[str, int] = {}
    for name, fn in fetchers:
        items = fn(cfg)
        counts[name] = len(items)
        all_items.extend(items)
    return all_items, counts
