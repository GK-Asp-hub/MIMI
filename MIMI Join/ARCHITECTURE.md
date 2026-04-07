# MIMI Parser — Архитектура v2 (модульная)

## Проблемы текущей версии

1. **app.py — God Object** (1020 строк): авторизация, загрузка, автотаймеры, кеш, ошибки, SSE — всё в одном файле
2. **Два параллельных загрузчика** с разными архитектурами:
   - `upload.py` — ООП (наследование UploadTickets), SSE-прогресс, автоназначение
   - `manual_routes.py` — функциональный стиль, polling, свой hardcoded токен, свой дедупликатор
3. **Дублирование логики**: создание заявки, прогресс, стоп-флаги, обработка ошибок — написаны дважды
4. **Два разных дизайна**: index.html (Manrope, #0a0a0f) vs manual.html (Golos Text, #0d0f14)
5. **Справочники как .py файлы** — при обновлении данных надо перезапускать приложение
6. **Нет контракта для подключения модулей** — каждая интеграция требует перечитать весь проект

## Новая структура файлов

```
mimi_parser/
├── app.py                      ← Точка входа: 30-40 строк (Flask init + регистрация Blueprints)
├── settings.py                 ← Конфиг (без изменений)
├── requirements.txt
├── build.bat
│
├── core/                       ← Ядро (общие сервисы)
│   ├── __init__.py
│   ├── auth.py                 ← Авторизация ДОКС + ЦАФАП (из текущего auth.py)
│   ├── db.py                   ← SQLite-обёртки (из текущего db.py)
│   ├── exceptions.py           ← Кастомные исключения
│   ├── progress.py             ← **НОВЫЙ**: единый SSE-менеджер (очереди + стоп-флаги)
│   └── ticket_api.py           ← **НОВЫЙ**: единый метод создания заявки в ДОКС API
│
├── dictionaries/               ← Справочники
│   ├── __init__.py             ← Экспортирует все словари
│   ├── AREA.py
│   ├── DISTRICT.py
│   ├── EXECUTORS.py
│   ├── FIELD_INSPECTORS.py
│   ├── ISSUE.py
│   ├── ODH1.py
│   ├── PRIORITY.py
│   └── USERS.py
│
├── services/                   ← Бизнес-логика (не знает о Flask)
│   ├── __init__.py
│   ├── auto_assign.py          ← Автоназначение (из текущего, без изменений)
│   ├── excel_parser.py         ← Парсинг Excel → dict (из pandas_excel.py)
│   ├── portal_downloader.py    ← Скачивание с Портала
│   ├── cafap_downloader.py     ← Скачивание с ЦАФАП
│   └── screenshot.py           ← Скриншоты ЦАФАП (выделить из pandas_excel.py)
│
├── blueprints/                 ← Flask-модули (только HTTP-слой)
│   ├── __init__.py
│   ├── auth_bp.py              ← /api/auth/* (вынести из app.py, ~50 строк)
│   ├── auto_loader_bp.py       ← /api/upload, /api/download, /api/auto-download
│   ├── manual_loader_bp.py     ← /api/manual/* (переработанный manual_routes.py)
│   ├── cache_bp.py             ← /api/cached-files/*
│   ├── progress_bp.py          ← /api/progress/* SSE-стрим (единый для всех)
│   └── errors_bp.py            ← /api/errors/* (ошибки + retry)
│
├── templates/
│   ├── base.html               ← **НОВЫЙ**: единый layout (шрифты, CSS-vars, навбар)
│   ├── index.html              ← Наследует base.html
│   └── manual.html             ← Наследует base.html
│
├── static/
│   ├── css/
│   │   └── theme.css           ← **НОВЫЙ**: единый CSS (вынести из HTML)
│   └── js/
│       ├── progress.js         ← **НОВЫЙ**: единый SSE-клиент
│       └── common.js           ← Общие утилиты (форматирование дат и т.д.)
│
├── cafap_template/
│   └── template.html           ← Шаблон скриншотов (без изменений)
│
└── data/                       ← Рантайм-данные
    ├── database.db
    ├── auto_settings.json
    └── uploads/                ← Скачанные файлы
```

## Ключевые новые компоненты

### 1. core/progress.py — Единый менеджер прогресса

Заменяет: progress_queues + stop_flags из app.py + tasks + tasks_lock из manual_routes.py

```
class ProgressManager:
    - create_session(session_id) → Queue
    - send(session_id, message, percent, status, data)
    - stop(session_id)
    - is_stopped(session_id) → bool
    - stream(session_id) → SSE generator
    - cleanup(session_id)
```

Все Blueprints используют один и тот же ProgressManager. Фронтенд подключается к единому `/api/progress/<session_id>`.

### 2. core/ticket_api.py — Единый метод создания заявки

Заменяет: `_create_new_ticket()` из upload.py + `create_ticket()` из manual_routes.py

```
def create_ticket(payload: dict, token: str) → (ticket_id, error_msg)
```

Один метод, один формат, один обработчик ошибок.

### 3. templates/base.html — Единый layout

```html
<!DOCTYPE html>
<html lang="ru">
<head>
    <link href="theme.css">
    <link href="fonts">
    {% block head %}{% endblock %}
</head>
<body>
    <nav><!-- Единый навбар с активными ссылками --></nav>
    <div class="container">
        {% block content %}{% endblock %}
    </div>
    <script src="progress.js"></script>
    <script src="common.js"></script>
    {% block scripts %}{% endblock %}
</body>
</html>
```

### 4. static/css/theme.css — Единая дизайн-система

```css
:root {
    --bg:         #0b0d14;
    --surface:    #13161f;
    --surface2:   #1a1e2a;
    --border:     #232838;
    --accent:     #4f8ef7;
    --accent2:    #6ee7b7;
    --danger:     #f87171;
    --warn:       #fbbf24;
    --ok:         #4ade80;
    --text:       #e2e8f0;
    --muted:      #64748b;
    --font:       'Golos Text', sans-serif;
    --mono:       'JetBrains Mono', monospace;
    --radius:     10px;
}
```

## Контракт подключения нового модуля

Чтобы добавить новый модуль (например, "Мониторинг"), нужно:

### Шаг 1: Создать Blueprint (~30-50 строк)
```python
# blueprints/monitoring_bp.py
from flask import Blueprint, render_template, request, jsonify
from core.progress import progress_manager

monitoring_bp = Blueprint('monitoring', __name__)

@monitoring_bp.route('/monitoring')
def monitoring_page():
    return render_template('monitoring.html')

@monitoring_bp.route('/api/monitoring/start', methods=['POST'])
def start_monitoring():
    session_id = create_session_id('monitoring')
    # запуск фоновой задачи через threading
    return jsonify({'session_id': session_id})
```

### Шаг 2: Создать шаблон (наследует base.html)
```html
{% extends "base.html" %}
{% block content %}
    <!-- Только содержимое страницы -->
{% endblock %}
```

### Шаг 3: Зарегистрировать в app.py (1 строка)
```python
from blueprints.monitoring_bp import monitoring_bp
app.register_blueprint(monitoring_bp)
```

### Шаг 4: Добавить ссылку в навбар base.html (1 строка)
```html
<a href="/monitoring" class="nav-link">Мониторинг</a>
```

**Итого: 0 строк в чужих модулях, 0 перечитывания существующего кода.**

## План миграции (порядок работ)

### Фаза 1: Каркас (не ломает текущий функционал)
1. Создать структуру папок
2. Вынести `core/progress.py` и `core/ticket_api.py`
3. Создать `base.html` + `theme.css`
4. Переместить справочники в `dictionaries/`

### Фаза 2: Рефакторинг app.py → Blueprints
5. Вынести auth-роуты → `blueprints/auth_bp.py`
6. Вынести cache-роуты → `blueprints/cache_bp.py`
7. Вынести progress SSE → `blueprints/progress_bp.py`
8. Вынести errors → `blueprints/errors_bp.py`
9. Вынести загрузку → `blueprints/auto_loader_bp.py`
10. Рефакторинг `manual_routes.py` → `blueprints/manual_loader_bp.py` (использует общий progress + ticket_api)

### Фаза 3: Унификация фронтенда
11. `index.html` → наследует `base.html`, CSS вынесен
12. `manual.html` → наследует `base.html`, CSS вынесен
13. `progress.js` — единый SSE-клиент для обеих страниц

### Фаза 4: Сервисы
14. Выделить `services/screenshot.py` из `pandas_excel.py`
15. `services/excel_parser.py` — чистый парсер без побочных эффектов

## Что НЕ меняется

- `auth.py` — логика авторизации остаётся
- `data.py` — API-классы остаются  
- `db.py` — SQLite-обёртки остаются
- `auto_assign.py` — логика автоназначения остаётся
- `pandas_excel.py` — парсинг Excel остаётся (только выделяем screenshot)
- `upload.py` — классы загрузки остаются (меняется только вызов из Blueprint вместо app.py)
- `portal_downloader.py` / `cafap_downloader.py` — остаются как есть
- Все справочники — только перемещаются в папку

## Файлы для Claude при интеграции нового модуля

При подключении нового модуля отправлять только:
1. `ARCHITECTURE.md` (этот файл)
2. `core/progress.py` (интерфейс прогресса)
3. `core/ticket_api.py` (если модуль создаёт заявки)
4. Новый модуль
5. Указание: «подключи как Blueprint на /xxx»
