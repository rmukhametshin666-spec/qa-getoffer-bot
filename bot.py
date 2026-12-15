#!/usr/bin/env python3
"""
QA GetOffer Bot (@qa_getOffer_bot) — Multi-user Interactive Telegram Bot
Zero external dependencies (Python 3 stdlib + SQLite).

Features:
  - Interactive onboarding via inline buttons (5 steps) OR resume text auto-parsing
  - Shared background vacancy scraper (9 job sources, runs once per hour for all users)
  - Per-user filtering, scoring, deduplication, favorites, and hidden companies
  - Commands: /start, /now, /profile, /favorites, /pause, /resume, /help (+ /stats for admin)
"""

import argparse
import html
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from db import Database
from matcher import (
    EXCLUDE_OPTIONS,
    GEO_OPTIONS,
    LEVEL_OPTIONS,
    SKILL_OPTIONS,
    TRACK_OPTIONS,
    label_list,
    match_vacancies_for_user,
    parse_resume_text,
)
from scrapers import fetch_all_sources

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
CONFIG_PATH = BASE_DIR / "config.json"
DB_PATH = BASE_DIR / "bot.db"

USER_AGENT = "QAGetOfferBot/2.0 (https://github.com/rmukhametshin666-spec)"


def load_env(path: Path) -> Dict[str, str]:
    env = dict(os.environ)
    if path.exists():
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if not os.environ.get(k.strip()):
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


class TelegramClient:
    def __init__(self, token: str):
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"

    def call(self, method: str, payload: Optional[dict] = None, timeout: int = 35) -> dict:
        url = f"{self.base}/{method}"
        if payload is None:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        else:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
                method="POST",
            )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def send(
        self,
        chat_id: str,
        text: str,
        reply_markup: Optional[dict] = None,
        disable_preview: bool = True,
    ) -> Optional[dict]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": disable_preview,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            return self.call("sendMessage", payload, timeout=20)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                return {"ok": False, "error_code": 403, "blocked": True}
            print(f"[WARN] sendMessage({chat_id}) failed: {exc}", file=sys.stderr)
            return None
        except Exception as exc:
            print(f"[WARN] sendMessage({chat_id}) failed: {exc}", file=sys.stderr)
            return None

    def edit_text(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        reply_markup: Optional[dict] = None,
    ) -> None:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            self.call("editMessageText", payload, timeout=20)
        except urllib.error.HTTPError as exc:
            # Ignore "message is not modified" (400)
            if exc.code != 400:
                print(f"[WARN] editMessageText failed: {exc}", file=sys.stderr)
        except Exception as exc:
            print(f"[WARN] editMessageText failed: {exc}", file=sys.stderr)

    def edit_markup(
        self, chat_id: str, message_id: int, reply_markup: dict
    ) -> None:
        try:
            self.call(
                "editMessageReplyMarkup",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reply_markup": reply_markup,
                },
                timeout=20,
            )
        except Exception:
            pass

    def answer_cb(self, callback_id: str, text: str = "") -> None:
        try:
            self.call(
                "answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text},
                timeout=10,
            )
        except Exception:
            pass

    def download_file(self, file_id: str) -> bytes:
        info = self.call("getFile", {"file_id": file_id}, timeout=20)
        file_path = (info.get("result") or {}).get("file_path", "")
        if not file_path:
            raise RuntimeError("Telegram getFile returned empty file_path")
        url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.read()

    def set_commands(self) -> None:
        commands = [
            {"command": "start", "description": "Начать и настроить профиль"},
            {"command": "now", "description": "Прислать 5 свежих вакансий"},
            {"command": "profile", "description": "Мой профиль и фильтры"},
            {"command": "favorites", "description": "Сохранённые вакансии"},
            {"command": "pause", "description": "Поставить рассылку на паузу"},
            {"command": "resume", "description": "Возобновить рассылку"},
            {"command": "help", "description": "Как пользоваться ботом"},
        ]
        try:
            self.call("setMyCommands", {"commands": commands}, timeout=15)
        except Exception as exc:
            print(f"[WARN] setMyCommands failed: {exc}", file=sys.stderr)


def extract_text_from_pdf_bytes(data: bytes) -> str:
    """Lightweight stdlib PDF text extractor (handles uncompressed & FlateDecode streams)."""
    chunks: List[str] = []
    # Collect raw + FlateDecode decompressed streams
    streams = [data]
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = m.group(1)
        try:
            streams.append(zlib.decompress(raw))
        except Exception:
            streams.append(raw)
    for st in streams:
        # Extract literal strings inside (...)
        for sm in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", st):
            s = sm.group(1)
            for enc in ("utf-8", "cp1251", "latin-1"):
                try:
                    decoded = s.decode(enc)
                    if any(ch.isalpha() for ch in decoded):
                        chunks.append(decoded)
                    break
                except Exception:
                    continue
        # Also pull ASCII tech keywords directly from decoded text
        for word in re.findall(rb"[A-Za-z][A-Za-z0-9_+#./-]{1,30}", st):
            w = word.decode("ascii", errors="ignore")
            if len(w) >= 2:
                chunks.append(w)
    return " ".join(chunks)


# ---------------------------------------------------------------------------
# UI Builders (Keyboards & Messages)
# ---------------------------------------------------------------------------
def build_toggle_keyboard(
    field: str,
    options: list,
    selected: List[str],
    step: int,
    cols: int = 2,
) -> dict:
    sel_set = set(selected)
    rows = []
    buf = []
    for key, label in options:
        mark = "✅ " if key in sel_set else "⬜ "
        buf.append({"text": f"{mark}{label}", "callback_data": f"tgl:{field}:{key}:{step}"})
        if len(buf) == cols:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)

    nav = []
    if step > 1:
        nav.append({"text": "← Назад", "callback_data": f"step:{step - 1}"})
    if step < 5:
        nav.append({"text": "Далее →", "callback_data": f"step:{step + 1}"})
    else:
        nav.append({"text": "✅ Сохранить и получить вакансии", "callback_data": "save:go"})
    rows.append(nav)
    return {"inline_keyboard": rows}


def render_step(user: Dict[str, Any], step: int):
    if step == 1:
        text = (
            "<b>Шаг 1 из 5 · Твой уровень</b>\n"
            "Выбери один или несколько вариантов, затем нажми <b>Далее →</b>"
        )
        kb = build_toggle_keyboard("levels", LEVEL_OPTIONS, user["levels"], 1, cols=1)
    elif step == 2:
        text = (
            "<b>Шаг 2 из 5 · Направление QA</b>\n"
            "Какие направления тестирования тебе интересны?"
        )
        kb = build_toggle_keyboard("tracks", TRACK_OPTIONS, user["tracks"], 2, cols=2)
    elif step == 3:
        text = (
            "<b>Шаг 3 из 5 · Формат и география</b>\n"
            "Где ищешь работу? Можно отметить несколько."
        )
        kb = build_toggle_keyboard("geos", GEO_OPTIONS, user["geos"], 3, cols=2)
    elif step == 4:
        text = (
            "<b>Шаг 4 из 5 · Твой стек</b>\n"
            "Отметь инструменты, которыми владеешь — бот будет поднимать совпадения в топ."
        )
        kb = build_toggle_keyboard("skills", SKILL_OPTIONS, user["skills"], 4, cols=2)
    else:
        text = (
            "<b>Шаг 5 из 5 · Что скрывать (стоп-слова)</b>\n"
            "Отметь лишнее, чтобы не засорять ленту, и жми <b>Сохранить</b>!"
        )
        kb = build_toggle_keyboard("excludes", EXCLUDE_OPTIONS, user["excludes"], 5, cols=2)
    return text, kb


def format_profile_summary(user: Dict[str, Any], hidden_count: int = 0) -> str:
    status = "🟢 Активна" if user["is_active"] else "⏸ На паузе"
    custom_sk = ", ".join(user["custom_skills"]) if user["custom_skills"] else "—"
    custom_ex = ", ".join(user["custom_excludes"]) if user["custom_excludes"] else "—"
    return (
        "<b>👤 Твой QA-профиль</b>\n\n"
        f"• <b>Рассылка:</b> {status}\n"
        f"• <b>Уровень:</b> {html.escape(label_list(user['levels'], LEVEL_OPTIONS))}\n"
        f"• <b>Направления:</b> {html.escape(label_list(user['tracks'], TRACK_OPTIONS))}\n"
        f"• <b>Гео / формат:</b> {html.escape(label_list(user['geos'], GEO_OPTIONS))}\n"
        f"• <b>Стек:</b> {html.escape(label_list(user['skills'], SKILL_OPTIONS))}\n"
        f"• <b>Доп. навыки:</b> {html.escape(custom_sk)}\n"
        f"• <b>Скрываем:</b> {html.escape(label_list(user['excludes'], EXCLUDE_OPTIONS))}\n"
        f"• <b>Свои стоп-слова:</b> {html.escape(custom_ex)}\n"
        f"• <b>Скрытых компаний:</b> {hidden_count}"
    )


def build_profile_keyboard(user: Dict[str, Any]) -> dict:
    toggle_btn = (
        {"text": "⏸ Пауза", "callback_data": "ctl:pause"}
        if user["is_active"]
        else {"text": "▶️ Возобновить", "callback_data": "ctl:resume"}
    )
    return {
        "inline_keyboard": [
            [{"text": "🚀 Прислать 5 свежих вакансий", "callback_data": "more:5"}],
            [
                {"text": "⚙️ Настроить по кнопкам", "callback_data": "mode:wizard"},
                {"text": "📄 Загрузить резюме", "callback_data": "mode:resume"},
            ],
            [
                {"text": "➕ Свои навыки", "callback_data": "edit:custom_skills"},
                {"text": "➖ Свои стоп-слова", "callback_data": "edit:custom_excludes"},
            ],
            [toggle_btn],
        ]
    }


def format_vacancy_card(score: int, matched: List[str], v: Dict[str, Any]) -> str:
    badge = "🔥 Топ-матч" if score >= 6 else ("✅ Подходит" if score >= 3 else "🆕 Свежая QA")
    lines = [
        f"<b>{badge}</b> · <i>{html.escape(v['source_label'])}</i>",
        f"<b>{html.escape(v['title'])}</b>",
        f"🏢 {html.escape(v['company'])}",
        f"📍 {html.escape(v['location'])}",
        f"💰 ЗП: {html.escape(v['salary'])}",
        f"🧩 Опыт: {html.escape(v['experience'])}",
    ]
    if matched:
        tags = ", ".join(html.escape(m) for m in matched)
        lines.append(f"🎯 Совпадения: <code>{tags}</code>")
    snippet = v.get("snippet", "")
    if snippet:
        short = snippet[:220].rstrip() + ("…" if len(snippet) > 220 else "")
        lines.append(f"\n{html.escape(short)}")
    return "\n".join(lines)


def build_vacancy_keyboard(v: Dict[str, Any], is_fav: bool = False) -> dict:
    fav_label = "⭐ В избранном" if is_fav else "⭐ Сохранить"
    return {
        "inline_keyboard": [
            [{"text": "🔗 Открыть вакансию", "url": v["url"]}],
            [
                {"text": fav_label, "callback_data": f"fav:{v['id']}"},
                {"text": "🚫 Скрыть компанию", "callback_data": f"hide:{v['id']}"},
            ],
        ]
    }


# ---------------------------------------------------------------------------
# Bot Engine
# ---------------------------------------------------------------------------
class VacancyBotApp:
    def __init__(self, token: str, admin_chat_id: str, cfg: dict, db: Database):
        self.tg = TelegramClient(token)
        self.admin_chat_id = admin_chat_id
        self.cfg = cfg
        self.db = db
        self.db_lock = threading.Lock()
        self.scrape_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.bot_username = "qa_getOffer_bot"
        self.last_scrape_ts = 0.0
        self.last_scrape_counts: Dict[str, int] = {}
        self.last_scrape_at = ""

    def refresh_vacancies_cache(self, force: bool = False) -> int:
        with self.scrape_lock:
            now = time.time()
            if not force and (now - self.last_scrape_ts) < 300:
                return 0
            print("[SCRAPER] Fetching vacancies from all 9 sources...", flush=True)
            items, counts = fetch_all_sources(self.cfg)
            with self.db_lock:
                added = self.db.upsert_vacancies(items)
            self.last_scrape_ts = time.time()
            self.last_scrape_counts = dict(counts)
            self.last_scrape_at = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(self.last_scrape_ts))
            print(f"[SCRAPER] Counts={counts} | raw={len(items)} | new_in_db={added}", flush=True)
            return added

    def ensure_cache_ready(self) -> None:
        with self.db_lock:
            total = self.db.get_stats()["total_vacancies"]
        if total == 0:
            self.refresh_vacancies_cache(force=True)

    def send_matches_to_user(self, chat_id: str, limit: int = 5, silent_if_empty: bool = False) -> int:
        self.ensure_cache_ready()
        with self.db_lock:
            user = self.db.get_or_create_user(chat_id)
            unseen = self.db.get_unseen_vacancies(chat_id, limit=600)
            hidden = self.db.get_hidden_companies(chat_id)

        matched = match_vacancies_for_user(unseen, user, hidden)
        to_send = matched[:limit]

        if not to_send:
            if not silent_if_empty:
                self.tg.send(
                    chat_id,
                    "Пока все подходящие свежие вакансии уже отправлены.\n"
                    "Как только появятся новые — пришлю автоматически! Можешь также расширить фильтры в /profile.",
                )
            return 0

        sent = 0
        blocked = False
        for score, tags, v in to_send:
            text = format_vacancy_card(score, tags, v)
            kb = build_vacancy_keyboard(v, is_fav=False)
            res = self.tg.send(chat_id, text, reply_markup=kb)
            if res and res.get("blocked"):
                with self.db_lock:
                    self.db.update_user(chat_id, is_active=False)
                print(f"[INFO] User {chat_id} blocked bot (403) -> auto-paused", flush=True)
                blocked = True
                break
            if res and res.get("ok"):
                with self.db_lock:
                    self.db.mark_seen(chat_id, v["id"])
                sent += 1
                time.sleep(0.35)

        remaining = max(0, len(matched) - sent)
        if not blocked and not silent_if_empty and remaining > 0:
            self.tg.send(
                chat_id,
                f"Отправил <b>{sent}</b> лучших совпадений. В кэше осталось ещё <b>{remaining}</b> подходящих вакансий.",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "📥 Ещё 5 вакансий", "callback_data": "more:5"},
                            {"text": "⚙️ Изменить фильтры", "callback_data": "ctl:profile"},
                        ]
                    ]
                },
            )
        return sent

    def run_scheduled_cycle(self) -> None:
        self.refresh_vacancies_cache(force=True)
        with self.db_lock:
            cleaned = self.db.cleanup_old_vacancies(days=14)
            active_users = self.db.list_active_users()
        if cleaned:
            print(f"[CLEANUP] Removed {cleaned} vacancies older than 14 days", flush=True)
        print(f"[DISPATCH] Checking updates for {len(active_users)} active users...", flush=True)
        for u in active_users:
            try:
                sent = self.send_matches_to_user(
                    u["chat_id"], limit=u.get("max_per_batch", 5), silent_if_empty=True
                )
                if sent:
                    print(f"[DISPATCH] Sent {sent} to {u['chat_id']}", flush=True)
            except Exception as exc:
                print(f"[WARN] Dispatch to {u['chat_id']} failed: {exc}", file=sys.stderr)

    def start_background_scheduler(self) -> None:
        interval_min = int(self.cfg.get("poll_interval_minutes", 60))

        def loop() -> None:
            # Initial warm-up scrape shortly after startup
            try:
                self.refresh_vacancies_cache(force=True)
            except Exception as exc:
                print(f"[WARN] Initial scrape failed: {exc}", file=sys.stderr)
            while True:
                time.sleep(max(300, interval_min * 60))
                try:
                    self.run_scheduled_cycle()
                except Exception as exc:
                    print(f"[WARN] Scheduled cycle error: {exc}", file=sys.stderr)

        t = threading.Thread(target=loop, daemon=True)
        t.start()

    # -----------------------------------------------------------------------
    # Update Handlers
    # -----------------------------------------------------------------------
    def handle_message(self, msg: dict) -> None:
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        if not chat_id:
            return
        from_user = msg.get("from") or {}
        username = from_user.get("username", "")
        first_name = from_user.get("first_name", "")
        text = (msg.get("text") or msg.get("caption") or "").strip()
        doc = msg.get("document")

        with self.db_lock:
            user = self.db.get_or_create_user(chat_id, username, first_name)

        # Commands always reset FSM state
        if text.startswith("/"):
            cmd = text.split()[0].split("@")[0].lower()
            print(f"[EVENT] cmd={cmd} chat={chat_id}", flush=True)
            with self.db_lock:
                user = self.db.update_user(chat_id, state="idle")

            if cmd == "/start":
                name_hi = f", {html.escape(first_name)}" if first_name else ""
                welcome = (
                    f"Привет{name_hi}! 👋\n\n"
                    "Я <b>QA GetOffer Bot</b> — собираю свежие QA-вакансии сразу с <b>9 площадок</b> "
                    "(HH.ru, Habr Career, GetMatch, GeekJob, Cofinder, OfferClaw, 6 Telegram-каналов QA и международная удалёнка) "
                    "и отбираю только те, что подходят под твой профиль.\n\n"
                    "Выбери, как удобно настроить поиск:"
                )
                kb = {
                    "inline_keyboard": [
                        [{"text": "⚡ Настроить по кнопкам (1 мин)", "callback_data": "mode:wizard"}],
                        [{"text": "📄 Настроить по моему резюме", "callback_data": "mode:resume"}],
                    ]
                }
                if user["onboarded"]:
                    kb["inline_keyboard"].append(
                        [{"text": "👤 Открыть мой текущий профиль", "callback_data": "ctl:profile"}]
                    )
                self.tg.send(chat_id, welcome, reply_markup=kb)
                return

            if cmd == "/now":
                if not user["onboarded"]:
                    self.tg.send(chat_id, "Сначала настрой профиль за 1 минуту через /start 👇")
                    return
                self.tg.send(chat_id, "Ищу лучшие свежие вакансии под твой профиль… 🔎")
                self.send_matches_to_user(chat_id, limit=5, silent_if_empty=False)
                return

            if cmd == "/profile":
                with self.db_lock:
                    hidden_cnt = len(self.db.get_hidden_companies(chat_id))
                self.tg.send(
                    chat_id,
                    format_profile_summary(user, hidden_cnt),
                    reply_markup=build_profile_keyboard(user),
                )
                return

            if cmd == "/favorites":
                with self.db_lock:
                    favs = self.db.get_favorites(chat_id, limit=15)
                if not favs:
                    self.tg.send(
                        chat_id,
                        "В избранном пока пусто. Нажимай <b>⭐ Сохранить</b> под интересными вакансиями!",
                    )
                    return
                lines = ["<b>⭐ Твои сохранённые вакансии:</b>\n"]
                for idx, v in enumerate(favs, 1):
                    lines.append(
                        f"{idx}. <a href=\"{html.escape(v['url'])}\">{html.escape(v['title'])}</a> "
                        f"— {html.escape(v['company'])} ({html.escape(v['salary'])})"
                    )
                self.tg.send(chat_id, "\n".join(lines))
                return

            if cmd == "/pause":
                with self.db_lock:
                    self.db.update_user(chat_id, is_active=False)
                self.tg.send(
                    chat_id,
                    "⏸ Авторассылка на паузе. Когда захочешь вернуться — нажми /resume или /now.",
                )
                return

            if cmd == "/resume":
                with self.db_lock:
                    self.db.update_user(chat_id, is_active=True)
                self.tg.send(
                    chat_id,
                    "▶️ Авторассылка возобновлена! Буду присылать свежие совпадения.",
                )
                return

            if cmd == "/stats" and self.admin_chat_id and chat_id == self.admin_chat_id:
                with self.db_lock:
                    st = self.db.get_stats()
                by_src = st.get("by_source", {})
                source_labels = [
                    ("hh", "HH.ru"),
                    ("habr", "Habr"),
                    ("getmatch", "GetMatch"),
                    ("geekjob", "GeekJob"),
                    ("cofinder", "Cofinder"),
                    ("offerclaw", "OfferClaw"),
                    ("tg", "Telegram"),
                    ("remotive", "Remotive"),
                    ("jobicy", "Jobicy"),
                ]
                src_lines = []
                for key, label in source_labels:
                    last_cnt = self.last_scrape_counts.get(key)
                    db_cnt = by_src.get(key, 0)
                    if last_cnt is None:
                        icon = "⚪"
                        last_txt = "—"
                    elif last_cnt > 0:
                        icon = "🟢"
                        last_txt = str(last_cnt)
                    else:
                        icon = "🔴"
                        last_txt = "0"
                    src_lines.append(f"{icon} <b>{label}:</b> {last_txt} за прогон · {db_cnt} в БД")
                last_run_info = f"\n<i>Последний прогон: {self.last_scrape_at}</i>" if self.last_scrape_at else ""
                self.tg.send(
                    chat_id,
                    "<b>📊 Статистика @qa_getOffer_bot (Admin)</b>\n\n"
                    f"• Всего пользователей: <b>{st['total_users']}</b>\n"
                    f"• Активных (с профилем): <b>{st['active_users']}</b>\n"
                    f"• Вакансий в кэше БД: <b>{st['total_vacancies']}</b>\n"
                    f"• Отправлено карточек: <b>{st['total_sent']}</b>\n"
                    f"• Добавлено в избранное: <b>{st['total_favorites']}</b>\n\n"
                    "<b>📡 Источники (9 площадок):</b>\n"
                    + "\n".join(src_lines)
                    + last_run_info,
                )
                return

            # /help or unknown
            share_text = urllib.parse.quote(
                "Нашел удобный бесплатный бот с QA-вакансиями с HH, Хабра, GetMatch, GeekJob и TG-каналов — настраивается за минуту под твое резюме!"
            )
            share_url = f"https://t.me/share/url?url=https://t.me/{self.bot_username}&text={share_text}"
            self.tg.send(
                chat_id,
                "<b>Как пользоваться QA GetOffer Bot:</b>\n"
                "• /start — пройти настройку по кнопкам или вставить резюме (текст / PDF)\n"
                "• /now — получить 5 лучших свежих вакансий прямо сейчас\n"
                "• /profile — изменить фильтры, добавить свои навыки или стоп-слова\n"
                "• /favorites — список сохранённых вакансий\n"
                "• /pause и /resume — пауза / возобновление авторассылки\n\n"
                "Под каждой вакансией можно нажать <b>⭐ Сохранить</b> или <b>🚫 Скрыть компанию</b>.\n\n"
                "💬 Идеи, баги и обратная связь: @saturdays_son",
                reply_markup={
                    "inline_keyboard": [
                        [{"text": "📤 Поделиться ботом с коллегами", "url": share_url}]
                    ]
                },
            )
            return

        # Handle FSM text or document inputs
        state = user.get("state", "idle")
        if state == "await_resume":
            resume_text = text
            if doc and not resume_text:
                fname = (doc.get("file_name") or "").lower()
                fsize = int(doc.get("file_size") or 0)
                if fsize > 10 * 1024 * 1024:
                    self.tg.send(chat_id, "Файл слишком большой (>10 МБ). Пришли, пожалуйста, резюме текстом.")
                    return
                try:
                    raw_bytes = self.tg.download_file(doc["file_id"])
                    if fname.endswith((".txt", ".md")):
                        resume_text = raw_bytes.decode("utf-8", errors="ignore")
                    elif fname.endswith(".pdf"):
                        resume_text = extract_text_from_pdf_bytes(raw_bytes)
                    else:
                        self.tg.send(
                            chat_id,
                            "Поддерживаю <b>текст</b> сообщением, а также файлы <b>.pdf / .txt / .md</b>. "
                            "Проще всего скопировать текст резюме и вставить сюда 👇",
                        )
                        return
                except Exception as exc:
                    print(f"[WARN] Resume file download failed: {exc}", file=sys.stderr)
                    self.tg.send(chat_id, "Не удалось прочитать файл — скопируй, пожалуйста, текст резюме и отправь сообщением.")
                    return

            if len(resume_text.strip()) < 15:
                self.tg.send(
                    chat_id,
                    "Не удалось извлечь достаточно текста из резюме (возможно, PDF сохранён как картинка).\n"
                    "Просто скопируй текст своего резюме (или список навыков от 15 символов) и отправь сообщением — или нажми /start для настройки по кнопкам.",
                )
                return
            parsed = parse_resume_text(resume_text)
            with self.db_lock:
                user = self.db.update_user(
                    chat_id,
                    levels=parsed["levels"],
                    tracks=parsed["tracks"],
                    geos=parsed["geos"],
                    skills=parsed["skills"],
                    excludes=parsed["excludes"],
                    state="idle",
                )
            summary = (
                "<b>✅ Разобрал твоё резюме! Вот что получилось:</b>\n\n"
                + format_profile_summary(user)
                + "\n\nВсё верно? Можешь сразу получить вакансии или подправить любой пункт."
            )
            kb = {
                "inline_keyboard": [
                    [{"text": "✅ Подтвердить и получить вакансии", "callback_data": "save:go"}],
                    [{"text": "✏️ Подправить по шагам", "callback_data": "mode:wizard"}],
                ]
            }
            self.tg.send(chat_id, summary, reply_markup=kb)
            return

        if state == "await_custom_skills":
            items = [x.strip() for x in text.replace("\n", ",").split(",") if x.strip()]
            if text.strip() == "-":
                items = []
            with self.db_lock:
                user = self.db.update_user(chat_id, custom_skills=items[:15], state="idle")
                hidden_cnt = len(self.db.get_hidden_companies(chat_id))
            self.tg.send(
                chat_id,
                "✅ Доп. навыки обновлены!\n\n" + format_profile_summary(user, hidden_cnt),
                reply_markup=build_profile_keyboard(user),
            )
            return

        if state == "await_custom_excludes":
            items = [x.strip() for x in text.replace("\n", ",").split(",") if x.strip()]
            if text.strip() == "-":
                items = []
            with self.db_lock:
                user = self.db.update_user(chat_id, custom_excludes=items[:20], state="idle")
                hidden_cnt = len(self.db.get_hidden_companies(chat_id))
            self.tg.send(
                chat_id,
                "✅ Свои стоп-слова обновлены!\n\n" + format_profile_summary(user, hidden_cnt),
                reply_markup=build_profile_keyboard(user),
            )
            return

        # Default response to plain text
        self.tg.send(
            chat_id,
            "Используй меню команд: /now — свежие вакансии, /profile — настройки, /start — заново настроить поиск.",
        )

    def handle_callback(self, cb: dict) -> None:
        cb_id = cb.get("id", "")
        data = cb.get("data", "")
        msg = cb.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id", ""))
        message_id = msg.get("message_id")
        if not chat_id or not data:
            self.tg.answer_cb(cb_id)
            return

        with self.db_lock:
            user = self.db.get_or_create_user(chat_id)

        parts = data.split(":")
        action = parts[0]
        print(f"[EVENT] cb={data} chat={chat_id}", flush=True)

        if action == "mode":
            sub = parts[1]
            if sub == "wizard":
                with self.db_lock:
                    user = self.db.update_user(chat_id, state="idle")
                text, kb = render_step(user, 1)
                self.tg.edit_text(chat_id, message_id, text, reply_markup=kb)
                self.tg.answer_cb(cb_id)
                return
            if sub == "resume":
                with self.db_lock:
                    self.db.update_user(chat_id, state="await_resume")
                self.tg.answer_cb(cb_id, "Жду текст или PDF резюме 👇")
                self.tg.send(
                    chat_id,
                    "<b>📄 Настройка по резюме</b>\n\n"
                    "Отправь сюда <b>текст своего резюме</b> (можно просто скопировать с HH / LinkedIn: должность, навыки и «О себе») "
                    "или прикрепи файл <b>.pdf / .txt</b>.\n\n"
                    "Я сам определю уровень, направления, стек и стоп-слова!",
                    reply_markup={
                        "inline_keyboard": [
                            [{"text": "⚡ Перейти к кнопкам", "callback_data": "mode:wizard"}]
                        ]
                    },
                )
                return

        if action == "tgl" and len(parts) == 4:
            field, key, step_str = parts[1], parts[2], parts[3]
            if field in ("levels", "tracks", "geos", "skills", "excludes"):
                cur_list = list(user.get(field, []))
                if key in cur_list:
                    cur_list.remove(key)
                else:
                    cur_list.append(key)
                with self.db_lock:
                    user = self.db.update_user(chat_id, **{field: cur_list})
                _, kb = render_step(user, int(step_str))
                self.tg.edit_markup(chat_id, message_id, kb)
            self.tg.answer_cb(cb_id)
            return

        if action == "step" and len(parts) == 2:
            step = int(parts[1])
            text, kb = render_step(user, step)
            self.tg.edit_text(chat_id, message_id, text, reply_markup=kb)
            self.tg.answer_cb(cb_id)
            return

        if action == "save" and parts[1] == "go":
            with self.db_lock:
                user = self.db.update_user(chat_id, onboarded=True, is_active=True, state="idle")
                hidden_cnt = len(self.db.get_hidden_companies(chat_id))
            self.tg.edit_text(
                chat_id,
                message_id,
                "🎉 <b>Профиль сохранён!</b>\n\n"
                + format_profile_summary(user, hidden_cnt)
                + "\n\nПодбираю первые 5 свежих вакансий… 🔎",
            )
            self.tg.answer_cb(cb_id, "Профиль сохранён!")
            self.send_matches_to_user(chat_id, limit=5, silent_if_empty=False)
            return

        if action == "more":
            cnt = int(parts[1]) if len(parts) > 1 else 5
            self.tg.answer_cb(cb_id, "Загружаю вакансии…")
            self.send_matches_to_user(chat_id, limit=cnt, silent_if_empty=False)
            return

        if action == "fav" and len(parts) == 2:
            vid = int(parts[1])
            with self.db_lock:
                is_fav = self.db.toggle_favorite(chat_id, vid)
                v = self.db.get_vacancy_by_id(vid)
            if v:
                self.tg.edit_markup(chat_id, message_id, build_vacancy_keyboard(v, is_fav=is_fav))
            self.tg.answer_cb(cb_id, "Добавлено в ⭐ Избранное" if is_fav else "Убрано из избранного")
            return

        if action == "hide" and len(parts) == 2:
            vid = int(parts[1])
            with self.db_lock:
                v = self.db.get_vacancy_by_id(vid)
                if v:
                    self.db.hide_company(chat_id, v["company"])
            comp = v["company"] if v else "компанию"
            self.tg.answer_cb(cb_id, f"Скрыл «{comp}» из твоих подборок")
            return

        if action == "edit":
            sub = parts[1]
            if sub == "custom_skills":
                with self.db_lock:
                    self.db.update_user(chat_id, state="await_custom_skills")
                self.tg.send(
                    chat_id,
                    "Напиши дополнительные ключевые слова через запятую (например: <code>Foodtech, HoReCa, WireMock, SoapUI</code>).\n"
                    "Чтобы очистить — отправь <code>-</code>.",
                )
            elif sub == "custom_excludes":
                with self.db_lock:
                    self.db.update_user(chat_id, state="await_custom_excludes")
                self.tg.send(
                    chat_id,
                    "Напиши дополнительные стоп-слова через запятую (например: <code>Кипр, казино, PHP</code>).\n"
                    "Чтобы очистить — отправь <code>-</code>.",
                )
            self.tg.answer_cb(cb_id)
            return

        if action == "ctl":
            sub = parts[1]
            if sub == "profile":
                with self.db_lock:
                    hidden_cnt = len(self.db.get_hidden_companies(chat_id))
                self.tg.send(
                    chat_id,
                    format_profile_summary(user, hidden_cnt),
                    reply_markup=build_profile_keyboard(user),
                )
            elif sub == "pause":
                with self.db_lock:
                    user = self.db.update_user(chat_id, is_active=False)
                    hidden_cnt = len(self.db.get_hidden_companies(chat_id))
                self.tg.edit_text(
                    chat_id,
                    message_id,
                    format_profile_summary(user, hidden_cnt),
                    reply_markup=build_profile_keyboard(user),
                )
                self.tg.answer_cb(cb_id, "Рассылка на паузе")
                return
            elif sub == "resume":
                with self.db_lock:
                    user = self.db.update_user(chat_id, is_active=True)
                    hidden_cnt = len(self.db.get_hidden_companies(chat_id))
                self.tg.edit_text(
                    chat_id,
                    message_id,
                    format_profile_summary(user, hidden_cnt),
                    reply_markup=build_profile_keyboard(user),
                )
                self.tg.answer_cb(cb_id, "Рассылка возобновлена!")
                return
            self.tg.answer_cb(cb_id)
            return

        self.tg.answer_cb(cb_id)

    def run_forever(self) -> None:
        me = self.tg.call("getMe")
        self.bot_username = me["result"].get("username", self.bot_username)
        print(f"[BOT] Started multi-user bot @{self.bot_username} (db={self.db.db_path})", flush=True)
        self.tg.set_commands()
        self.start_background_scheduler()

        def _handle_signal(signum, _frame):
            print(f"\n[BOT] Received signal {signum}, stopping gracefully...", flush=True)
            self.stop_event.set()

        signal.signal(signal.SIGTERM, _handle_signal)
        signal.signal(signal.SIGINT, _handle_signal)

        offset = 0
        while not self.stop_event.is_set():
            try:
                res = self.tg.call(
                    "getUpdates",
                    {"offset": offset, "timeout": 20, "allowed_updates": ["message", "callback_query"]},
                    timeout=30,
                )
                for upd in res.get("result", []):
                    offset = upd["update_id"] + 1
                    try:
                        if "message" in upd:
                            self.handle_message(upd["message"])
                        elif "callback_query" in upd:
                            self.handle_callback(upd["callback_query"])
                    except Exception as exc:
                        print(f"[ERROR] Update {upd.get('update_id')} error: {exc}", file=sys.stderr)
            except KeyboardInterrupt:
                break
            except Exception as exc:
                if self.stop_event.is_set():
                    break
                print(f"[WARN] Polling error: {exc}. Retrying in 5s...", file=sys.stderr)
                self.stop_event.wait(5)

        with self.db_lock:
            self.db.close()
        print("[BOT] Shutdown complete.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="QA GetOffer Multi-User Telegram Bot")
    parser.add_argument("--once", action="store_true", help="Run one scrape + dispatch cycle and exit")
    args = parser.parse_args()

    env = load_env(ENV_PATH)
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    admin_id = env.get("ADMIN_CHAT_ID", "").strip()
    db_path = Path(env.get("DB_PATH", str(DB_PATH)))

    if not token:
        print("[ERROR] TELEGRAM_BOT_TOKEN is missing in .env or environment", file=sys.stderr)
        return 1

    db = Database(db_path)
    app = VacancyBotApp(token, admin_id, cfg, db)

    if args.once:
        app.run_scheduled_cycle()
        db.close()
        return 0

    app.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
