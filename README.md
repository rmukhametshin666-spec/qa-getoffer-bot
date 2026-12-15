# QA GetOffer Bot — [`@qa_getOffer_bot`](https://t.me/qa_getOffer_bot)

[![Открыть бота в Telegram](https://img.shields.io/badge/Telegram-@qa__getOffer__bot-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](https://t.me/qa_getOffer_bot)
![Python 3](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![SQLite WAL](https://img.shields.io/badge/SQLite-WAL-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Railway_24%2F7-2496ED?style=for-the-badge&logo=docker&logoColor=white)

Мультипользовательский Telegram-бот мониторинга свежих QA-вакансий из **9 источников**.  
Чистый **Python 3** (zero external dependencies) + **SQLite (WAL)** + **Docker** + **unit-тесты**.  
👉 Запустить готового бота прямо сейчас: **[https://t.me/qa_getOffer_bot](https://t.me/qa_getOffer_bot)**

---

## Возможности
- **Быстрый онбординг (`/start`):** настройка за 1 минуту по inline-кнопкам (5 шагов) **или** вставка текста/PDF резюме — бот сам определяет уровень, направления, географию, стек и стоп-слова.
- **Персональный подбор для каждого пользователя:** отдельные профили, скоринг совпадений, история просмотренного (без дублей), избранное (`/favorites`) и скрытие компаний.
- **Единый кэш с автоочисткой:** фоновый сборщик опрашивает 9 площадок 1 раз в час для всех пользователей сразу и чистит записи старше 14 дней (сохраняя избранное).
- **9 подключённых источников:**
  1. **HH.ru RSS** (без опыта удалённо, 1–3 года удалённо, Junior Москва/СПб, все города СНГ)
  2. **Habr Career RSS** (Manual QA, Junior QA, Тестировщик)
  3. **GetMatch API** (Manual QA + AQA)
  4. **GeekJob API** (QA)
  5. **Cofinder API** (QA + Тестировщик — прямые вакансии с карьерных сайтов компаний)
  6. **OfferClaw API** (QA: Intern, Junior, Middle, без грейда и свежие позиции)
  7. **6 Telegram-каналов QA** (`@forallqa`, `@qa_chillout_jobs`, `@qajoboffer`, `@jobforqa`, `@yuniorapp`, `@young_june`)
  8. **Remotive API** (международная удалёнка)
  9. **Jobicy API** (международная удалёнка)

## Архитектура
```text
qa-getoffer-bot/
├── bot.py               # Telegram long-polling, FSM, inline UI, фоновый планировщик, graceful shutdown
├── db.py                # SQLite (WAL): users, vacancies, user_seen, user_hidden_companies
├── scrapers.py          # Парсеры 9 площадок
├── matcher.py           # Персональный фильтр, скоринг и автопарсер резюме
├── config.json          # Настройки источников и интервала опроса
├── tests/test_bot.py    # Unit-тесты (unittest)
├── Dockerfile           # Docker-образ для деплоя (Railway / VPS)
└── docker-compose.yml   # Запуск 24/7 с persistent volume и ротацией логов
```

## Команды бота
- `/start` — настроить профиль по кнопкам или загрузить резюме (текст / PDF)
- `/now` — прислать 5 свежих вакансий прямо сейчас
- `/profile` — посмотреть и изменить фильтры, добавить свои навыки или стоп-слова
- `/favorites` — сохранённые вакансии
- `/pause` / `/resume` — пауза и возобновление авторассылки
- `/help` — инструкция и кнопка «Поделиться ботом»
- `/stats` — статистика бота *(только для `ADMIN_CHAT_ID`)*

---

## Тестирование проекта (QA)

Проект покрыт базовыми автоматическими unit-тестами и прошёл ручную E2E-проверку в продакшене:

- **Unit-тесты (`tests/test_bot.py`, стандартный `unittest`):**
  - разбор резюме Manual Junior QA vs Middle AQA (определение треков, грейда, географии, стека и автодобавление стоп-слов);
  - изоляция данных между пользователями (персональные фильтры, избранное `/favorites`, скрытые компании);
  - фильтрация и скоринг вакансий с проверкой стоп-слов (`senior`, `1c`, `aqa`, `usa_only`);
  - автоочистка кэша вакансий старше 14 дней без удаления вакансий, добавленных в избранное;
  - парсинг, дедупликация и нормализация вакансий из новых API-источников (`Cofinder`, `OfferClaw`).
- **Ручное E2E и production smoke-тестирование (Railway):**
  - прохождение 5-шагового мастера настройки по inline-кнопкам и сценария загрузки резюме (текст + `.pdf`);
  - интеграционная проверка всех 9 источников данных (обработка недоступности публичного HH API `403` через переход на HH RSS `200 OK`, отсечение нерелевантных вакансий из Habr RSS, live-проверка JSON API Cofinder, OfferClaw и GetMatch);
  - проверка сохранения состояния SQLite на примонтированном volume `/app/data` при перезапуске контейнера и корректной остановки по `SIGTERM`.

Запуск unit-тестов:
```bash
python3 -m unittest discover -s tests -v
```

---

## Быстрый старт

### 1. Локально
```bash
cp .env.example .env
# Впиши TELEGRAM_BOT_TOKEN (от @BotFather) и ADMIN_CHAT_ID в .env
./run.sh
```

### 2. Деплой 24/7 на VPS (Docker Compose)
```bash
cp .env.example .env
# Заполни .env
docker compose up -d --build
```
База данных сохраняется в `./data/bot.db` и не теряется при пересборке контейнера.

### 3. Деплой на Railway / Fly.io / Render
1. Подключи репозиторий с проектом (`Dockerfile` определится автоматически).
2. Задай переменные окружения:
   - `TELEGRAM_BOT_TOKEN` — токен от `@BotFather`
   - `ADMIN_CHAT_ID` — твой Telegram ID
   - `DB_PATH=/app/data/bot.db`
   - `RAILWAY_RUN_UID=0` *(для доступа к примонтированному volume на Railway)*
3. Подключи Persistent Volume на `/app/data`.
