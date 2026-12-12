"""
Per-user vacancy matching, scoring, and resume text auto-parser.
"""

from typing import Any, Dict, List, Tuple

LEVEL_OPTIONS = [
    ("intern", "Стажёр / Без опыта"),
    ("junior", "Junior (до 1 года)"),
    ("middle", "Junior+ / Middle (1–3)"),
]

TRACK_OPTIONS = [
    ("manual", "Manual QA"),
    ("web_api", "Web / REST API"),
    ("mobile", "Mobile (iOS/Android)"),
    ("aqa", "Automation (AQA)"),
]

GEO_OPTIONS = [
    ("remote_ru", "Удалёнка (РФ / СНГ)"),
    ("remote_en", "Удалёнка (Мир / EN)"),
    ("moscow", "Москва"),
    ("spb", "Санкт-Петербург"),
    ("relocation", "Релокация / Зарубеж"),
    ("any", "Любой город / Везде"),
]

SKILL_OPTIONS = [
    ("postman", "Postman"),
    ("rest", "REST API"),
    ("swagger", "Swagger"),
    ("sql", "SQL / Postgres"),
    ("charles", "Charles Proxy"),
    ("devtools", "DevTools"),
    ("mobile", "Mobile"),
    ("kibana", "Kibana / Sentry"),
    ("kafka", "Kafka"),
    ("git", "Git"),
    ("linux", "Linux"),
    ("jira", "Jira / Test IT"),
    ("python", "Python / Pytest"),
    ("js", "JS / Cypress / PW"),
]

EXCLUDE_OPTIONS = [
    ("senior", "Senior / Lead / Старший"),
    ("1c", "1С"),
    ("aqa", "Только AQA / Автотесты"),
    ("gamedev", "GameDev / Unity"),
    ("igaming", "iGaming / Gambling"),
    ("embedded", "ПЛК / Embedded / C++"),
    ("usa_only", "USA Only"),
]

# Expand preset keys to keyword lists
SKILL_KEYWORDS_MAP: Dict[str, List[str]] = {
    "postman": ["postman"],
    "rest": ["rest", "api", "http", "json", "soap"],
    "swagger": ["swagger", "openapi"],
    "sql": ["sql", "postgres", "mysql", "dbeaver", "бд"],
    "charles": ["charles", "fiddler", "сниффер"],
    "devtools": ["devtools", "chrome", "html", "css"],
    "mobile": ["mobile", "мобильн", "ios", "android", "apk", "testflight"],
    "kibana": ["kibana", "sentry", "grafana", "jaeger", "логи", "logs"],
    "kafka": ["kafka", "rabbitmq", "wiremock"],
    "git": ["git", "gitlab", "github"],
    "linux": ["linux", "bash", "консоль"],
    "jira": ["jira", "confluence", "test it", "testit", "testrail", "трекер"],
    "python": ["python", "pytest", "requests"],
    "js": ["javascript", "typescript", "cypress", "playwright", "selenium"],
}

EXCLUDE_KEYWORDS_MAP: Dict[str, List[str]] = {
    "senior": ["senior", "старший", "ведущий", "lead", "тимлид", "руководитель", "head of", "principal", "director", "staff ", "архитектор"],
    "1c": ["1с", "1c"],
    "aqa": ["aqa", "sdet", "qa automation", "automation qa", "автоматизатор", "автоматизирован", "playwright", "selenium", "cypress", "java", "python", "golang", "c#", "стажёр по автоматизации"],
    "gamedev": ["gamedev", "unity", "unreal", "геймдев"],
    "igaming": ["igaming", "gambling", "гемблинг", "беттинг"],
    "embedded": ["плк", "асу тп", "embedded", "c++", "hardware", "микроконтроллер"],
    "usa_only": ["usa only", "us only", "united states only"],
}

ALWAYS_REQUIRE_TITLE = [
    "qa",
    "тестиров",
    "quality",
    "test",
    "инженер по качеству",
    "контроль качества",
    "sdet",
    "aqa",
]

ALWAYS_EXCLUDE_TITLE = [
    "developer",
    "аналитик",
    "clinical",
    "physician",
    "nurse",
    "medical",
    "manufacturing",
    "менеджер по продажам",
]


def parse_resume_text(text: str) -> Dict[str, Any]:
    """Extract QA level, tracks, skills, geos, and sensible excludes from pasted resume text."""
    t = text.lower()

    # 1. Skills
    detected_skills = []
    for key, kws in SKILL_KEYWORDS_MAP.items():
        if any(kw in t for kw in kws):
            detected_skills.append(key)
    if not detected_skills:
        detected_skills = ["postman", "rest", "sql", "devtools", "git", "jira"]

    # 2. Tracks
    tracks = []
    if any(w in t for w in ("manual", "ручн", "чек-лист", "тест-кейс", "баг-репорт")):
        tracks.append("manual")
    if any(w in t for w in ("rest", "api", "postman", "devtools", "web", "веб")):
        tracks.append("web_api")
    if any(w in t for w in ("mobile", "мобильн", "ios", "android", "testflight", "apk")):
        tracks.append("mobile")
    has_aqa = any(w in t for w in ("playwright", "cypress", "selenium", "pytest", "sdet", "aqa", "автотест"))
    # Avoid false positive on "простые автотесты в Postman" or "планирую изучить Cypress"
    if has_aqa and not ("в работе" in t and "cypress" in t):
        if any(w in t for w in ("playwright", "selenium", "pytest", "sdet", "aqa")):
            tracks.append("aqa")
    if not tracks:
        tracks = ["manual", "web_api"]

    # 3. Levels
    levels = []
    if any(w in t for w in ("стажер", "стажёр", "intern", "trainee", "без опыта", "начинающ")):
        levels.append("intern")
    if any(w in t for w in ("junior", "младш", "джун")) or not levels:
        levels.append("junior")
    if any(w in t for w in ("middle", "мидл", "2 года", "3 года")):
        levels.append("middle")

    # 4. Geos
    geos = []
    if any(w in t for w in ("удален", "удалён", "remote")):
        geos.append("remote_ru")
    if any(w in t for w in ("english", "английск", "worldwide", "international", "b2", "c1")):
        geos.append("remote_en")
    if "москв" in t or "moscow" in t:
        geos.append("moscow")
    if "петербург" in t or "спб" in t:
        geos.append("spb")
    if any(w in t for w in ("релокац", "relocation", "зарубеж", "европ", "europe", "кипр", "cyprus", "ереван", "тбилиси", "белград")):
        geos.append("relocation")
    if not geos:
        geos = ["remote_ru"]

    # 5. Excludes
    excludes = ["senior", "usa_only"]
    if "1с" not in t and "1c" not in t:
        excludes.append("1c")
    if "aqa" not in tracks:
        excludes.append("aqa")
    if "unity" not in t and "gamedev" not in t:
        excludes.append("gamedev")
    if "embedded" not in t and "плк" not in t:
        excludes.append("embedded")

    return {
        "levels": list(dict.fromkeys(levels)),
        "tracks": list(dict.fromkeys(tracks)),
        "geos": list(dict.fromkeys(geos)),
        "skills": list(dict.fromkeys(detected_skills)),
        "excludes": list(dict.fromkeys(excludes)),
    }


def match_vacancies_for_user(
    vacancies: List[Dict[str, Any]],
    user: Dict[str, Any],
    hidden_companies: List[str],
) -> List[Tuple[int, List[str], Dict[str, Any]]]:
    levels = set(user.get("levels", []))
    tracks = set(user.get("tracks", []))
    geos = set(user.get("geos", []))
    skills = user.get("skills", [])
    excludes = user.get("excludes", [])
    custom_skills = [s.lower() for s in user.get("custom_skills", []) if s.strip()]
    custom_excludes = [s.lower() for s in user.get("custom_excludes", []) if s.strip()]
    hidden_set = set(hidden_companies)

    # Build expanded exclude keywords
    ex_title_kws = list(ALWAYS_EXCLUDE_TITLE) + custom_excludes
    for ex_key in excludes:
        if ex_key != "usa_only":
            ex_title_kws.extend(EXCLUDE_KEYWORDS_MAP.get(ex_key, []))

    # If user wants AQA, do not exclude aqa keywords
    if "aqa" in tracks and "aqa" in excludes:
        aqa_kws = set(EXCLUDE_KEYWORDS_MAP["aqa"])
        ex_title_kws = [k for k in ex_title_kws if k not in aqa_kws]

    # If user didn't pick middle, softly exclude explicit Middle+ / Middle if they only want intern
    if levels == {"intern"}:
        ex_title_kws.extend(["middle", "мидл"])

    # Build skill keywords for scoring
    boost_kws: List[str] = list(custom_skills)
    for sk in skills:
        boost_kws.extend(SKILL_KEYWORDS_MAP.get(sk, [sk]))
    if "manual" in tracks:
        boost_kws.extend(["manual", "ручн"])
    if "intern" in levels:
        boost_kws.extend(["стажер", "стажёр", "trainee", "intern", "без опыта"])
    if "junior" in levels:
        boost_kws.extend(["junior", "младш"])
    boost_kws = list(dict.fromkeys(boost_kws))

    allow_en_boards = "remote_en" in geos or "any" in geos
    block_usa_only = "usa_only" in excludes

    scored: List[Tuple[int, List[str], Dict[str, Any]]] = []
    for v in vacancies:
        title_l = v["title"].lower()
        comp_l = v["company"].lower()
        loc_l = v["location"].lower()
        exp_l = v["experience"].lower()
        src = v["source"]

        # Hidden company check
        if comp_l in hidden_set:
            continue

        # EN international boards filter
        if src in ("remotive", "jobicy") and not allow_en_boards:
            continue

        # Must be a QA role
        if not any(req in title_l for req in ALWAYS_REQUIRE_TITLE):
            continue

        # Exclude keywords
        if any(ex in title_l for ex in ex_title_kws):
            continue

        if "senior" in excludes and any(
            w in exp_l for w in ("senior", "director", "lead", "principal")
        ):
            continue

        if block_usa_only and (
            any(u in loc_l for u in ("usa only", "us only", "united states only"))
            or loc_l.endswith("· usa")
        ):
            continue

        # Geo score & soft filter
        geo_score = 0
        is_remote = any(w in loc_l for w in ("удален", "удалён", "remote"))
        if "remote_ru" in geos and is_remote and src not in ("remotive", "jobicy"):
            geo_score += 2
        if "remote_en" in geos and src in ("remotive", "jobicy"):
            geo_score += 2
        if "moscow" in geos and ("москв" in loc_l or "moscow" in loc_l):
            geo_score += 2
        if "spb" in geos and ("петербург" in loc_l or "спб" in loc_l):
            geo_score += 2
        if "relocation" in geos and any(
            w in f"{loc_l} {title_l}"
            for w in ("релокац", "relocation", "cyprus", "кипр", "европ", "europe", "грузи", "армен", "ереван", "серб", "казахстан", "дубай", "оаэ", "польш")
        ):
            geo_score += 3

        # If user selected ONLY specific city (no remote, no any), skip unrelated cities
        if geos and "any" not in geos and "remote_ru" not in geos and "remote_en" not in geos:
            if geo_score == 0 and src != "tg" and src != "habr":
                continue

        haystack = f"{title_l} {v.get('snippet', '').lower()} {comp_l}"
        matched: List[str] = []
        score = geo_score
        for kw in boost_kws:
            if kw in haystack:
                if kw not in matched:
                    matched.append(kw)
                score += 2 if kw in title_l else 1

        if v.get("salary") and v["salary"] not in (
            "не указана",
            "см. в описании",
            "см. вакансию",
            "см. в посте",
        ):
            score += 1

        scored.append((score, matched[:8], v))

    scored.sort(key=lambda x: (x[0], x[2].get("id", 0)), reverse=True)
    return scored


def label_list(keys: List[str], options: List[Tuple[str, str]]) -> str:
    opt_map = dict(options)
    names = [opt_map.get(k, k) for k in keys]
    return ", ".join(names) if names else "не выбрано"
