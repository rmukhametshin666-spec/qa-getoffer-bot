import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import Database
from matcher import match_vacancies_for_user, parse_resume_text
from scrapers import fetch_cofinder_vacancies, fetch_offerclaw_vacancies


class TestMatcherAndResumeParser(unittest.TestCase):
    def test_parse_manual_junior_resume(self):
        text = (
            "Junior QA Engineer Manual REST API Postman Swagger SQL PostgreSQL "
            "Charles Proxy DevTools Mobile iOS Android Удалённо"
        )
        res = parse_resume_text(text)
        self.assertIn("manual", res["tracks"])
        self.assertIn("mobile", res["tracks"])
        self.assertNotIn("aqa", res["tracks"])
        self.assertIn("postman", res["skills"])
        self.assertIn("charles", res["skills"])
        self.assertIn("aqa", res["excludes"])
        self.assertIn("1c", res["excludes"])

    def test_parse_middle_aqa_resume(self):
        text = (
            "Middle QA Automation Engineer Python Pytest Playwright Selenium "
            "Remote Worldwide B2 English"
        )
        res = parse_resume_text(text)
        self.assertIn("aqa", res["tracks"])
        self.assertIn("middle", res["levels"])
        self.assertIn("remote_en", res["geos"])
        self.assertNotIn("aqa", res["excludes"])


class TestMultiUserDatabaseAndMatching(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")
        self.sample_vacancies = [
            {
                "source": "hh",
                "id": "101",
                "source_label": "HH",
                "title": "Junior Manual QA (Postman, SQL)",
                "company": "FoodTech App",
                "location": "Москва · Удалённо",
                "salary": "90 000 ₽",
                "experience": "Без опыта",
                "snippet": "REST API, Charles Proxy",
                "url": "https://hh.ru/vacancy/101",
                "published_at": "2026-12-12",
            },
            {
                "source": "hh",
                "id": "102",
                "source_label": "HH",
                "title": "Middle QA Automation (Python Playwright)",
                "company": "CloudCorp",
                "location": "Удалённо",
                "salary": "180 000 ₽",
                "experience": "1–3 года",
                "snippet": "Pytest, CI/CD",
                "url": "https://hh.ru/vacancy/102",
                "published_at": "2026-12-12",
            },
            {
                "source": "hh",
                "id": "103",
                "source_label": "HH",
                "title": "Senior QA Lead 1C",
                "company": "LegacySoft",
                "location": "Москва",
                "salary": "250 000 ₽",
                "experience": "Senior",
                "snippet": "1C",
                "url": "https://hh.ru/vacancy/103",
                "published_at": "2026-12-12",
            },
            {
                "source": "remotive",
                "id": "104",
                "source_label": "Remotive",
                "title": "QA Engineer",
                "company": "USOnlyInc",
                "location": "Remote · USA",
                "salary": "$90k",
                "experience": "Mid",
                "snippet": "API",
                "url": "https://remotive.com/104",
                "published_at": "2026-12-12",
            },
        ]
        self.db.upsert_vacancies(self.sample_vacancies)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_per_user_isolation_favorites_and_hide_company(self):
        u_manual = self.db.get_or_create_user("1", "u1", "ManualUser")
        u_manual = self.db.update_user(
            "1",
            levels=["intern", "junior"],
            tracks=["manual", "web_api"],
            geos=["remote_ru"],
            skills=["postman", "sql", "charles"],
            excludes=["senior", "1c", "aqa", "usa_only"],
            onboarded=True,
        )

        u_aqa = self.db.get_or_create_user("2", "u2", "AqaUser")
        u_aqa = self.db.update_user(
            "2",
            levels=["middle"],
            tracks=["aqa"],
            geos=["remote_ru", "remote_en"],
            skills=["python"],
            excludes=["senior", "1c", "usa_only"],
            onboarded=True,
        )

        m_manual = match_vacancies_for_user(self.db.get_unseen_vacancies("1"), u_manual, [])
        m_aqa = match_vacancies_for_user(self.db.get_unseen_vacancies("2"), u_aqa, [])

        self.assertEqual([v["external_id"] for _, _, v in m_manual], ["101"])
        self.assertEqual([v["external_id"] for _, _, v in m_aqa], ["102", "101"])

        # Favorites & hidden companies are isolated per user
        vid101 = m_manual[0][2]["id"]
        self.assertTrue(self.db.toggle_favorite("1", vid101))
        self.assertEqual(len(self.db.get_favorites("1")), 1)
        self.assertEqual(len(self.db.get_favorites("2")), 0)

        self.db.hide_company("1", "FoodTech App")
        m_manual_after = match_vacancies_for_user(
            self.db.get_unseen_vacancies("1"), u_manual, self.db.get_hidden_companies("1")
        )
        self.assertEqual(len(m_manual_after), 0)

    def test_cleanup_preserves_favorites(self):
        self.db.get_or_create_user("1", "u1", "User")
        vacs = self.db.get_unseen_vacancies("1")
        fav_id = vacs[0]["id"]
        self.db.toggle_favorite("1", fav_id)

        old_ts = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        self.db.conn.execute("UPDATE vacancies SET fetched_at = ?", (old_ts,))
        self.db.conn.commit()

        deleted = self.db.cleanup_old_vacancies(days=14)
        self.assertEqual(deleted, 3)
        self.assertIsNotNone(self.db.get_vacancy_by_id(fav_id))


class TestNewScrapers(unittest.TestCase):
    def test_cofinder_scraper_parses_and_deduplicates(self):
        payload = {
            "items": [
                {
                    "id": 170134,
                    "title": "Junior QA Engineer",
                    "company_name": "Сбер",
                    "location": "Москва",
                    "work_format": "remote",
                    "is_remote": True,
                    "salary": None,
                    "salary_min": 90000,
                    "salary_max": 120000,
                    "experience_level": "Junior",
                    "description": "Тестирование API и Web",
                    "requirements": ["Postman", "SQL"],
                    "url": "https://rabota.sber.ru/vacancy/1",
                    "found_at": "2026-12-15T10:00:00Z",
                },
                {
                    "id": 170134,
                    "title": "Duplicate",
                },
                {
                    "id": 170135,
                    "title": "Тестировщик ПО",
                    "company_name": "FoodTech",
                    "location": "",
                    "work_format": "hybrid",
                    "is_remote": False,
                    "salary": None,
                    "url": None,
                },
            ]
        }
        cfg = {"cofinder": {"enabled": True, "urls": ["https://cofinder.ru/api/v1/vacancies/?search=QA"]}}
        with patch("scrapers.http_get", return_value=json.dumps(payload).encode("utf-8")):
            items = fetch_cofinder_vacancies(cfg)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["source"], "cofinder")
        self.assertEqual(items[0]["location"], "Москва · Удалённо")
        self.assertEqual(items[0]["salary"], "90000 – 120000 ₽")
        self.assertIn("Postman", items[0]["snippet"])
        self.assertEqual(items[1]["url"], "https://cofinder.ru/vacancy/170135")

    def test_offerclaw_scraper_parses_and_skips_inactive(self):
        payload = {
            "vacancies": [
                {
                    "id": "abc-1",
                    "title": "Junior Manual QA",
                    "company": "MWS",
                    "grade": ["Junior"],
                    "workFormat": ["Удалённо"],
                    "countries": ["Russia"],
                    "cities": [],
                    "location": "Russia",
                    "tags": ["QA", "Postman", "SQL"],
                    "salary_raw": None,
                    "description": None,
                    "status": "active",
                    "slug": "junior-manual-qa-abc1",
                    "url": None,
                    "posted_at": "2026-12-15T00:08:53Z",
                },
                {
                    "id": "abc-2",
                    "title": "Closed QA",
                    "status": "closed",
                },
            ]
        }
        cfg = {"offerclaw": {"enabled": True, "urls": ["https://offerclaw.app/api/vacancies?categories=QA"]}}
        with patch("scrapers.http_get", return_value=json.dumps(payload).encode("utf-8")):
            items = fetch_offerclaw_vacancies(cfg)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "offerclaw")
        self.assertEqual(items[0]["location"], "Russia · Удалённо")
        self.assertEqual(items[0]["experience"], "Junior")
        self.assertEqual(items[0]["url"], "https://offerclaw.app/vacancy/junior-manual-qa-abc1")
        self.assertIn("Postman", items[0]["snippet"])

    def test_auto_pause_on_403_and_stats_by_source(self):
        from bot import VacancyBotApp

        with tempfile.TemporaryDirectory() as tmpdir:
            db = Database(Path(tmpdir) / "test.db")
            db.upsert_vacancies([
                {
                    "id": "cofinder:1",
                    "source": "cofinder",
                    "source_label": "Cofinder",
                    "title": "Junior QA Engineer",
                    "company": "Acme",
                    "location": "Удалённо",
                    "salary": "100 000 ₽",
                    "experience": "Junior",
                    "snippet": "Postman SQL",
                    "url": "https://cofinder.ru/vacancy/1",
                    "published_at": "2026-12-15",
                },
                {
                    "id": "offerclaw:2",
                    "source": "offerclaw",
                    "source_label": "OfferClaw",
                    "title": "Manual QA",
                    "company": "Beta",
                    "location": "Удалённо",
                    "salary": "не указана",
                    "experience": "Junior",
                    "snippet": "Web Mobile",
                    "url": "https://offerclaw.app/vacancy/2",
                    "published_at": "2026-12-15",
                },
            ])
            st = db.get_stats()
            self.assertEqual(st["by_source"], {"cofinder": 1, "offerclaw": 1})

            db.get_or_create_user("939927794", "blocked_user")
            db.update_user("939927794", onboarded=True, is_active=True, levels=["junior"], tracks=["manual"], geos=["remote_ru"])

            app = VacancyBotApp("dummy-token", "1", {}, db)
            app.tg.send = lambda *args, **kwargs: {"ok": False, "error_code": 403, "blocked": True}
            sent = app.send_matches_to_user("939927794", limit=5, silent_if_empty=True)
            self.assertEqual(sent, 0)
            self.assertFalse(db.get_or_create_user("939927794")["is_active"])
            db.close()


if __name__ == "__main__":
    unittest.main()
