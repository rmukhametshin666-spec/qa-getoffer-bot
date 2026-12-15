"""
SQLite storage layer for multi-user QA Vacancy Bot.
Tables:
  - users: per-user profile, preferences, FSM state, pause flag
  - vacancies: shared cache of fetched vacancies from all job boards
  - user_seen: per-user delivery history & favorites
  - user_hidden_companies: per-user blocked companies
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_PROFILE = {
    "levels": ["intern", "junior"],
    "tracks": ["manual", "web_api"],
    "geos": ["remote_ru"],
    "skills": ["postman", "rest", "api", "sql", "devtools", "charles", "git", "jira"],
    "excludes": ["senior", "1c", "aqa", "usa_only"],
    "custom_skills": [],
    "custom_excludes": [],
    "max_per_batch": 5,
    "is_active": 1,
    "onboarded": 0,
    "state": "idle",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA busy_timeout=5000;")
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                chat_id TEXT PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                levels_json TEXT NOT NULL,
                tracks_json TEXT NOT NULL,
                geos_json TEXT NOT NULL,
                skills_json TEXT NOT NULL,
                excludes_json TEXT NOT NULL,
                custom_skills_json TEXT NOT NULL DEFAULT '[]',
                custom_excludes_json TEXT NOT NULL DEFAULT '[]',
                max_per_batch INTEGER NOT NULL DEFAULT 5,
                is_active INTEGER NOT NULL DEFAULT 1,
                onboarded INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'idle',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS vacancies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                source_label TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT NOT NULL,
                salary TEXT NOT NULL,
                experience TEXT NOT NULL,
                snippet TEXT NOT NULL,
                url TEXT NOT NULL,
                published_at TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                UNIQUE(source, external_id)
            );

            CREATE TABLE IF NOT EXISTS user_seen (
                chat_id TEXT NOT NULL,
                vacancy_id INTEGER NOT NULL,
                is_favorite INTEGER NOT NULL DEFAULT 0,
                sent_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, vacancy_id)
            );

            CREATE TABLE IF NOT EXISTS user_hidden_companies (
                chat_id TEXT NOT NULL,
                company_lower TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, company_lower)
            );

            CREATE INDEX IF NOT EXISTS idx_vacancies_fetched ON vacancies(fetched_at DESC);
            CREATE INDEX IF NOT EXISTS idx_user_seen_chat ON user_seen(chat_id);
            """
        )
        self.conn.commit()

    def _row_to_user(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "chat_id": row["chat_id"],
            "username": row["username"],
            "first_name": row["first_name"],
            "levels": json.loads(row["levels_json"]),
            "tracks": json.loads(row["tracks_json"]),
            "geos": json.loads(row["geos_json"]),
            "skills": json.loads(row["skills_json"]),
            "excludes": json.loads(row["excludes_json"]),
            "custom_skills": json.loads(row["custom_skills_json"]),
            "custom_excludes": json.loads(row["custom_excludes_json"]),
            "max_per_batch": row["max_per_batch"],
            "is_active": bool(row["is_active"]),
            "onboarded": bool(row["onboarded"]),
            "state": row["state"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_or_create_user(
        self, chat_id: str, username: str = "", first_name: str = ""
    ) -> Dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM users WHERE chat_id = ?", (str(chat_id),)
        ).fetchone()
        if row:
            if username != row["username"] or first_name != row["first_name"]:
                self.conn.execute(
                    "UPDATE users SET username = ?, first_name = ?, updated_at = ? WHERE chat_id = ?",
                    (username or "", first_name or "", now_iso(), str(chat_id)),
                )
                self.conn.commit()
                row = self.conn.execute(
                    "SELECT * FROM users WHERE chat_id = ?", (str(chat_id),)
                ).fetchone()
            return self._row_to_user(row)

        ts = now_iso()
        self.conn.execute(
            """
            INSERT INTO users (
                chat_id, username, first_name,
                levels_json, tracks_json, geos_json, skills_json, excludes_json,
                custom_skills_json, custom_excludes_json,
                max_per_batch, is_active, onboarded, state, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(chat_id),
                username or "",
                first_name or "",
                json.dumps(DEFAULT_PROFILE["levels"]),
                json.dumps(DEFAULT_PROFILE["tracks"]),
                json.dumps(DEFAULT_PROFILE["geos"]),
                json.dumps(DEFAULT_PROFILE["skills"]),
                json.dumps(DEFAULT_PROFILE["excludes"]),
                "[]",
                "[]",
                DEFAULT_PROFILE["max_per_batch"],
                1,
                0,
                "idle",
                ts,
                ts,
            ),
        )
        self.conn.commit()
        return self.get_or_create_user(chat_id, username, first_name)

    def update_user(self, chat_id: str, **fields: Any) -> Dict[str, Any]:
        col_map = {
            "levels": ("levels_json", json.dumps),
            "tracks": ("tracks_json", json.dumps),
            "geos": ("geos_json", json.dumps),
            "skills": ("skills_json", json.dumps),
            "excludes": ("excludes_json", json.dumps),
            "custom_skills": ("custom_skills_json", json.dumps),
            "custom_excludes": ("custom_excludes_json", json.dumps),
            "max_per_batch": ("max_per_batch", int),
            "is_active": ("is_active", lambda v: 1 if v else 0),
            "onboarded": ("onboarded", lambda v: 1 if v else 0),
            "state": ("state", str),
        }
        sets = []
        vals = []
        for k, v in fields.items():
            if k in col_map:
                col, conv = col_map[k]
                sets.append(f"{col} = ?")
                vals.append(conv(v))
        if sets:
            sets.append("updated_at = ?")
            vals.append(now_iso())
            vals.append(str(chat_id))
            self.conn.execute(
                f"UPDATE users SET {', '.join(sets)} WHERE chat_id = ?", vals
            )
            self.conn.commit()
        row = self.conn.execute(
            "SELECT * FROM users WHERE chat_id = ?", (str(chat_id),)
        ).fetchone()
        return self._row_to_user(row)

    def list_active_users(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM users WHERE is_active = 1 AND onboarded = 1"
        ).fetchall()
        return [self._row_to_user(r) for r in rows]

    def upsert_vacancies(self, items: List[Dict[str, Any]]) -> int:
        ts = now_iso()
        added = 0
        for v in items:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO vacancies (
                    source, external_id, source_label, title, company,
                    location, salary, experience, snippet, url, published_at, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    v["source"],
                    str(v["id"]),
                    v["source_label"],
                    v["title"],
                    v["company"],
                    v["location"],
                    v["salary"],
                    v["experience"],
                    v.get("snippet", ""),
                    v["url"],
                    v.get("published_at", ""),
                    ts,
                ),
            )
            if cur.rowcount > 0:
                added += 1
        self.conn.commit()
        return added

    def get_unseen_vacancies(self, chat_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT v.* FROM vacancies v
            WHERE NOT EXISTS (
                SELECT 1 FROM user_seen us
                WHERE us.chat_id = ? AND us.vacancy_id = v.id
            )
            ORDER BY v.id DESC
            LIMIT ?
            """,
            (str(chat_id), limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_vacancy_by_id(self, vacancy_id: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM vacancies WHERE id = ?", (vacancy_id,)
        ).fetchone()
        return dict(row) if row else None

    def mark_seen(self, chat_id: str, vacancy_id: int) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO user_seen (chat_id, vacancy_id, is_favorite, sent_at)
            VALUES (?, ?, 0, ?)
            """,
            (str(chat_id), vacancy_id, now_iso()),
        )
        self.conn.commit()

    def toggle_favorite(self, chat_id: str, vacancy_id: int) -> bool:
        row = self.conn.execute(
            "SELECT is_favorite FROM user_seen WHERE chat_id = ? AND vacancy_id = ?",
            (str(chat_id), vacancy_id),
        ).fetchone()
        if not row:
            self.conn.execute(
                "INSERT INTO user_seen (chat_id, vacancy_id, is_favorite, sent_at) VALUES (?, ?, 1, ?)",
                (str(chat_id), vacancy_id, now_iso()),
            )
            self.conn.commit()
            return True
        new_val = 0 if row["is_favorite"] else 1
        self.conn.execute(
            "UPDATE user_seen SET is_favorite = ? WHERE chat_id = ? AND vacancy_id = ?",
            (new_val, str(chat_id), vacancy_id),
        )
        self.conn.commit()
        return bool(new_val)

    def get_favorites(self, chat_id: str, limit: int = 15) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT v.* FROM vacancies v
            JOIN user_seen us ON us.vacancy_id = v.id
            WHERE us.chat_id = ? AND us.is_favorite = 1
            ORDER BY us.sent_at DESC
            LIMIT ?
            """,
            (str(chat_id), limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def hide_company(self, chat_id: str, company: str) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO user_hidden_companies (chat_id, company_lower, created_at)
            VALUES (?, ?, ?)
            """,
            (str(chat_id), company.strip().lower(), now_iso()),
        )
        self.conn.commit()

    def get_hidden_companies(self, chat_id: str) -> List[str]:
        rows = self.conn.execute(
            "SELECT company_lower FROM user_hidden_companies WHERE chat_id = ?",
            (str(chat_id),),
        ).fetchall()
        return [r["company_lower"] for r in rows]

    def cleanup_old_vacancies(self, days: int = 14) -> int:
        """Delete cached vacancies older than N days unless saved as favorite by any user."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        cur = self.conn.execute(
            """
            DELETE FROM vacancies
            WHERE fetched_at < ?
              AND id NOT IN (SELECT vacancy_id FROM user_seen WHERE is_favorite = 1)
            """,
            (cutoff,),
        )
        deleted = cur.rowcount
        if deleted > 0:
            self.conn.execute(
                "DELETE FROM user_seen WHERE vacancy_id NOT IN (SELECT id FROM vacancies)"
            )
        self.conn.commit()
        return deleted

    def close(self) -> None:
        self.conn.close()

    def get_stats(self) -> Dict[str, Any]:
        total_users = self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active_users = self.conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_active = 1 AND onboarded = 1"
        ).fetchone()[0]
        total_vac = self.conn.execute("SELECT COUNT(*) FROM vacancies").fetchone()[0]
        total_sent = self.conn.execute("SELECT COUNT(*) FROM user_seen").fetchone()[0]
        total_fav = self.conn.execute(
            "SELECT COUNT(*) FROM user_seen WHERE is_favorite = 1"
        ).fetchone()[0]
        src_rows = self.conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM vacancies GROUP BY source"
        ).fetchall()
        by_source = {r["source"]: r["cnt"] for r in src_rows}
        return {
            "total_users": total_users,
            "active_users": active_users,
            "total_vacancies": total_vac,
            "total_sent": total_sent,
            "total_favorites": total_fav,
            "by_source": by_source,
        }
