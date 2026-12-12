# QA GetOffer Bot (`@qa_getOffer_bot`)

Мультипользовательский Telegram-бот мониторинга свежих QA-вакансий из **7 источников**.  
Чистый **Python 3** (zero external dependencies) + **SQLite (WAL)** + **Docker** + **unit-тесты**.

---

## Возможности
- **Быстрый онбординг (`/start`):** настройка за 1 минуту по inline-кнопкам (5 шагов) **или** вставка текста/PDF резюме — бот сам определяет уровень, направления, географию, стек и стоп-слова.
- **Персональный подбор для каждого пользователя:** отдельные профили, скоринг совпадений, история просмотренного (без дублей), избранное (`/favorites`) и скрытие компаний.
- **Единый кэш с автоочисткой:** фоновый сборщик опрашивает 7 площадок 1 раз в час для всех пользователей сразу и чистит записи старше 14 дней (сохраняя избранное).
- **7 подключённых источников:**
  1. **HH.ru RSS** (без опыта удалённо, 1–3 года удалённо, Junior Москва/СПб, все города СНГ)
  2. **Habr Career RSS** (Manual QA, Junior QA, Тестировщик)
  3. **GetMatch API** (Manual QA + AQA)
  4. **GeekJob API** (QA)
  5. **6 Telegram-каналов QA** (`@forallqa`, `@qa_chillout_jobs`, `@qajoboffer`, `@jobforqa`, `@yuniorapp`, `@young_june`)
  6. **Remotive API** (международная удалёнка)
  7. **Jobicy API** (международная удалёнка)

## Архитектура
```text
qa-getoffer-bot/
├── bot.py               # Telegram long-polling, FSM, inline UI, фоновый планировщик, graceful shutdown
├── db.py                # SQLite (WAL): users, vacancies, user_seen, user_hidden_companies
├── scrapers.py          # Парсеры 7 площадок
├── matcher.py           # Персональный фильтр, скоринг и автопарсер резюме
├── config.json          # Настройки источников и интервала опроса
├── tests/test_bot.py    # Unit-тесты (unittest)
├── Dockerfile           # Non-root production-образ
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
3. Подключи Persistent Volume на `/app/data`.

## Запуск тестов
```bash
python3 -m unittest discover -s tests -v
```
