import os
import sys
import json
import queue
import threading
import webbrowser
from datetime import datetime, timedelta

from flask import Flask, render_template, request, jsonify, Response, send_file
import pandas as pd

import settings
from auth import get_token_with_credentials, get_token, check_token
from data import IssueData, CafapTicketData, PortalTicketData
from db import UserDataBase, AreaDataBase, DistrictDataBase, CafapUser
from upload import UploadPortalToDocs, UploadCafapToDocs
from exceptions import AuthError


# ── Определяем базовую директорию (для PyInstaller) ──
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

os.chdir(BASE_DIR)

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, 'templates'),
    static_folder=os.path.join(BASE_DIR, 'static')
)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max upload

# Очередь для SSE сообщений
progress_queues: dict[str, queue.Queue] = {}

# Хранилище ошибочных заявок для редактирования и повторной отправки
error_sessions: dict[str, dict] = {}

# Флаги остановки
stop_flags: dict[str, bool] = {}

# Автозагрузка — состояние таймера
AUTO_SETTINGS_FILE = os.path.join(BASE_DIR, 'auto_settings.json')

auto_download_state = {
    'enabled': False,
    'interval_minutes': 60,
    'schedule_time': None,
    'mode': 'interval',
    'auto_upload': False,
    'timer': None,
    'active_session': None,  # текущая сессия автозагрузки для SSE
}


def _load_auto_settings():
    """Загружает настройки автозагрузки из файла."""
    try:
        if os.path.exists(AUTO_SETTINGS_FILE):
            with open(AUTO_SETTINGS_FILE, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            auto_download_state['enabled'] = saved.get('enabled', False)
            auto_download_state['interval_minutes'] = saved.get('interval_minutes', 60)
            auto_download_state['schedule_time'] = saved.get('schedule_time')
            auto_download_state['mode'] = saved.get('mode', 'interval')
            auto_download_state['auto_upload'] = saved.get('auto_upload', False)
            if auto_download_state['enabled']:
                _start_auto_timer()
    except Exception:
        pass


def _save_auto_settings():
    """Сохраняет настройки автозагрузки в файл."""
    try:
        data = {
            'enabled': auto_download_state['enabled'],
            'interval_minutes': auto_download_state['interval_minutes'],
            'schedule_time': auto_download_state['schedule_time'],
            'mode': auto_download_state['mode'],
            'auto_upload': auto_download_state['auto_upload'],
        }
        with open(AUTO_SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_or_create_queue(session_id: str) -> queue.Queue:
    if session_id not in progress_queues:
        progress_queues[session_id] = queue.Queue()
    return progress_queues[session_id]


def send_progress(session_id: str, message: str, percent: int = -1,
                   status: str = 'progress', data: dict = None):
    """Отправить прогресс в SSE."""
    q = get_or_create_queue(session_id)
    payload = {
        'message': message,
        'percent': percent,
        'status': status,
    }
    if data:
        payload['data'] = data
    q.put(json.dumps(payload, ensure_ascii=False))


# ── Роуты ──

@app.route('/test123')
def test_page():
    return '<h1>Тест работает!</h1>'

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/auth/status')
def auth_status():
    """Проверка статуса авторизации."""
    user_db = UserDataBase()
    info = user_db.get_info_or_create_user()

    cafap_user = CafapUser()
    cafap_info = cafap_user.get_auth()

    docs_ok = False
    cafap_ok = False

    if info:
        try:
            token = get_token()
            check_token(token)
            docs_ok = True
        except Exception:
            docs_ok = False

    if cafap_info:
        cafap_ok = True

    # Проверяем авторизацию Портала (есть ли захардкоженные credentials)
    portal_ok = True  # Портал всегда доступен (login/pass в portal_downloader.py)

    return jsonify({
        'os_user': os.getlogin(),
        'docs': {
            'authenticated': docs_ok,
            'login': info[0] if info else None
        },
        'cafap': {
            'authenticated': cafap_ok,
            'login': cafap_info.get('user') if cafap_info else None
        },
        'portal': {
            'authenticated': portal_ok
        },
        'auto_download': {
            'enabled': auto_download_state['enabled'],
            'interval_minutes': auto_download_state['interval_minutes'],
            'schedule_time': auto_download_state['schedule_time'],
            'mode': auto_download_state['mode'],
            'auto_upload': auto_download_state['auto_upload'],
            'active_session': auto_download_state.get('active_session'),
        }
    })


@app.route('/api/auth/docs', methods=['POST'])
def auth_docs():
    """Авторизация в ДОКС."""
    data = request.json
    login = data.get('login', '')
    password = data.get('password', '')

    if not login or not password:
        return jsonify({'error': 'Введите логин и пароль'}), 400

    try:
        token = get_token_with_credentials(login, password)
        return jsonify({'success': True, 'message': 'Авторизация в ДОКС успешна!'})
    except AuthError:
        return jsonify({'error': 'Неверный логин или пароль ДОКС'}), 401
    except Exception as err:
        return jsonify({'error': f'Ошибка подключения: {err}'}), 500


@app.route('/api/auth/cafap', methods=['POST'])
def auth_cafap():
    """Сохранение учётных данных ЦАФАП."""
    data = request.json
    login = data.get('login', '')
    password = data.get('password', '')

    if not login or not password:
        return jsonify({'error': 'Введите логин и пароль'}), 400

    try:
        cafap_user = CafapUser()
        cafap_user.update_user(login, password)
        return jsonify({'success': True, 'message': 'Данные ЦАФАП сохранены!'})
    except Exception as err:
        return jsonify({'error': f'Ошибка: {err}'}), 500


# ── Автозагрузка ──

@app.route('/api/download', methods=['POST'])
def download_report():
    """Скачать отчёт с Портала или ЦАФАП."""
    data = request.json
    source = data.get('source')  # 'portal' или 'cafap'
    period = data.get('period')  # 'today', 'yesterday', 'week', 'custom'
    date_from = data.get('date_from')  # DD.MM.YYYY
    date_to = data.get('date_to')      # DD.MM.YYYY
    auto_upload = data.get('auto_upload', False)

    if source not in ('portal', 'cafap'):
        return jsonify({'error': 'Укажите источник: portal или cafap'}), 400

    # Вычисляем даты
    today = datetime.now()
    dates = []

    if period == 'today':
        dates = [today.strftime('%d.%m.%Y')]
    elif period == 'yesterday':
        dates = [(today - timedelta(days=1)).strftime('%d.%m.%Y')]
    elif period == 'week':
        for i in range(7):
            d = today - timedelta(days=i)
            dates.append(d.strftime('%d.%m.%Y'))
        dates.reverse()
    elif period == 'custom' and date_from and date_to:
        dt_from = datetime.strptime(date_from, '%d.%m.%Y')
        dt_to = datetime.strptime(date_to, '%d.%m.%Y')
        d = dt_from
        while d <= dt_to:
            dates.append(d.strftime('%d.%m.%Y'))
            d += timedelta(days=1)
    else:
        dates = [today.strftime('%d.%m.%Y')]

    session_id = f"dl_{source}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    stop_flags[session_id] = False

    thread = threading.Thread(
        target=download_process,
        args=(source, dates, auto_upload, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({
        'success': True,
        'session_id': session_id,
        'source': source,
        'dates': dates
    })


def download_process(source: str, dates: list, auto_upload: bool, session_id: str):
    """Фоновый процесс скачивания и опциональной загрузки."""
    downloaded_files = []

    try:
        total_dates = len(dates)

        for idx, date_str in enumerate(dates):
            if stop_flags.get(session_id, False):
                send_progress(session_id, '⏹ Остановлено', -1, status='done',
                              data={'downloaded': len(downloaded_files), 'files': downloaded_files})
                return

            pct = int((idx / total_dates) * 80)
            send_progress(session_id, f'📥 Скачивание {source.upper()} за {date_str}... ({idx+1}/{total_dates})', pct)

            filepath = None

            if source == 'portal':
                try:
                    from portal_downloader import PortalDownloader
                    dl = PortalDownloader(
                        login='shakirov_6732',
                        password='#6#215Mario!#'
                    )
                    filepath = dl.download_portal_report(date_str=date_str, save_dir='uploads')
                except Exception as e:
                    send_progress(session_id, f'✗ Ошибка Портал за {date_str}: {e}', pct)

            elif source == 'cafap':
                try:
                    from cafap_downloader import CafapDownloader
                    dl = CafapDownloader()
                    filepath = dl.download_cafap_report(date_str=date_str, save_dir='uploads')
                except Exception as e:
                    send_progress(session_id, f'✗ Ошибка ЦАФАП за {date_str}: {e}', pct)

            if filepath:
                downloaded_files.append(filepath)
                send_progress(session_id, f'✓ Скачан: {os.path.basename(filepath)}', pct + 5)

        if not downloaded_files:
            send_progress(session_id, 'Не удалось скачать ни одного файла', 100, status='done',
                          data={'downloaded': 0, 'files': []})
            return

        # Автозагрузка в ДОКС
        if auto_upload:
            send_progress(session_id, f'📤 Загрузка {len(downloaded_files)} файлов в ДОКС...', 85)

            for fidx, fpath in enumerate(downloaded_files):
                if stop_flags.get(session_id, False):
                    break

                fname = os.path.basename(fpath)
                file_type = 'portal' if fname.startswith('ОИВ') else 'cafap'

                pct = 85 + int((fidx / len(downloaded_files)) * 15)
                send_progress(session_id, f'📤 Загрузка в ДОКС: {fname}...', pct)

                try:
                    _upload_file_to_docs(fpath, file_type, session_id)
                except Exception as e:
                    send_progress(session_id, f'✗ Ошибка загрузки {fname}: {e}', pct)

        result = {
            'downloaded': len(downloaded_files),
            'files': [os.path.basename(f) for f in downloaded_files],
            'auto_uploaded': auto_upload,
        }
        send_progress(session_id, f'✓ Готово! Скачано файлов: {len(downloaded_files)}', 100,
                       status='done', data=result)

    except Exception as e:
        send_progress(session_id, f'Ошибка: {e}', -1, status='error')
    finally:
        stop_flags.pop(session_id, None)


def _upload_file_to_docs(filepath: str, file_type: str, session_id: str):
    """Загрузка одного файла в ДОКС (внутренняя)."""
    def progress_cb(message, percent):
        send_progress(session_id, message, -1)

    def stop_check():
        return stop_flags.get(session_id, False)

    issues = IssueData()
    issue_dict = issues.create_dict_data()

    areas = AreaDataBase()
    area_dict = areas.create_areas_dict()

    districts = DistrictDataBase()
    district_dict = districts.create_districts_dict()

    if file_type == 'portal':
        uploader = UploadPortalToDocs(
            file_path=filepath,
            issue_dict=issue_dict,
            area_dict=area_dict,
            district_dict=district_dict,
            needed_columns=settings.PORTAL_NEEDED_COLUMNS,
            ticket_loader_cls=PortalTicketData,
            progress_callback=progress_cb,
            stop_check=stop_check
        )
        uploader.upload_tickets(filename='ОИВ', id_col_name='Номер сообщения')
    else:
        uploader = UploadCafapToDocs(
            file_path=filepath,
            issue_dict=issue_dict,
            area_dict=area_dict,
            district_dict=district_dict,
            needed_columns=settings.CAFAP_NEEDED_COLUMNS,
            ticket_loader_cls=CafapTicketData,
            progress_callback=progress_cb,
            stop_check=stop_check
        )
        uploader.upload_tickets(filename='ЦАФАП', id_col_name='ID предписания')


@app.route('/api/auto-download', methods=['POST'])
def set_auto_download():
    """Настройка автозагрузки."""
    data = request.json
    auto_download_state['enabled'] = data.get('enabled', False)
    auto_download_state['interval_minutes'] = data.get('interval_minutes', 60)
    auto_download_state['schedule_time'] = data.get('schedule_time')
    auto_download_state['mode'] = data.get('mode', 'interval')
    auto_download_state['auto_upload'] = data.get('auto_upload', False)

    # Останавливаем текущий таймер
    if auto_download_state.get('timer'):
        auto_download_state['timer'].cancel()
        auto_download_state['timer'] = None

    # Сохраняем в файл
    _save_auto_settings()

    if auto_download_state['enabled']:
        mode = auto_download_state['mode']
        if mode == 'interval':
            desc = f"каждые {auto_download_state['interval_minutes']} мин"
        else:
            desc = f"в {auto_download_state['schedule_time']}"
        upload_txt = ' + загрузка в ДОКС' if auto_download_state['auto_upload'] else ''
        _start_auto_timer()
        msg = f'Автозагрузка включена: {desc}{upload_txt}'
        print(f'[Авто] {msg}')
        return jsonify({'success': True, 'message': msg})
    else:
        msg = 'Автозагрузка выключена'
        print(f'[Авто] {msg}')
        return jsonify({'success': True, 'message': msg})


def _start_auto_timer():
    """Запуск таймера автозагрузки."""
    if not auto_download_state['enabled']:
        return

    mode = auto_download_state['mode']

    if mode == 'interval':
        interval_sec = auto_download_state['interval_minutes'] * 60
        t = threading.Timer(interval_sec, _auto_download_tick)
        t.daemon = True
        t.start()
        auto_download_state['timer'] = t
    elif mode == 'schedule':
        # Считаем секунды до ближайшего schedule_time
        sched = auto_download_state.get('schedule_time', '09:00')
        try:
            now = datetime.now()
            target = datetime.strptime(f"{now.strftime('%Y-%m-%d')} {sched}", '%Y-%m-%d %H:%M')
            if target <= now:
                target += timedelta(days=1)
            delay = (target - now).total_seconds()
            t = threading.Timer(delay, _auto_download_tick)
            t.daemon = True
            t.start()
            auto_download_state['timer'] = t
        except Exception:
            pass


def _auto_download_tick():
    """Срабатывание автозагрузки."""
    if not auto_download_state['enabled']:
        return

    today = datetime.now().strftime('%d.%m.%Y')
    auto_upload = auto_download_state.get('auto_upload', False)
    session_id = f"auto_{datetime.now().strftime('%Y%m%d%H%M%S')}"

    # Сохраняем активную сессию чтобы фронт мог подключиться
    auto_download_state['active_session'] = session_id

    thread = threading.Thread(
        target=_auto_download_both,
        args=(today, auto_upload, session_id),
        daemon=True
    )
    thread.start()

    # Перезапускаем таймер
    _start_auto_timer()


def _auto_download_both(date_str: str, auto_upload: bool, session_id: str):
    """Автоматическая загрузка Портал + ЦАФАП с прогрессом."""
    try:
        send_progress(session_id, f'🔄 Автозагрузка за {date_str}...', 5)

        # Портал
        try:
            from portal_downloader import PortalDownloader
            send_progress(session_id, '📥 Скачивание Портал...', 10)
            dl = PortalDownloader(login='shakirov_6732', password='#6#215Mario!#')
            fpath = dl.download_portal_report(date_str=date_str, save_dir='uploads')
            if fpath:
                send_progress(session_id, f'✓ Портал скачан: {os.path.basename(fpath)}', 30)
                if auto_upload:
                    send_progress(session_id, '📤 Загрузка Портал в ДОКС...', 35)
                    _upload_file_to_docs(fpath, 'portal', session_id)
            else:
                send_progress(session_id, '✗ Портал: не удалось скачать', 30)
        except Exception as e:
            send_progress(session_id, f'✗ Портал: {e}', 30)
            print(f'[Авто] Ошибка Портал: {e}')

        # ЦАФАП
        try:
            from cafap_downloader import CafapDownloader
            send_progress(session_id, '📥 Скачивание ЦАФАП...', 55)
            dl = CafapDownloader()
            fpath = dl.download_cafap_report(date_str=date_str, save_dir='uploads')
            if fpath:
                send_progress(session_id, f'✓ ЦАФАП скачан: {os.path.basename(fpath)}', 75)
                if auto_upload:
                    send_progress(session_id, '📤 Загрузка ЦАФАП в ДОКС...', 80)
                    _upload_file_to_docs(fpath, 'cafap', session_id)
            else:
                send_progress(session_id, '✗ ЦАФАП: не удалось скачать', 75)
        except Exception as e:
            send_progress(session_id, f'✗ ЦАФАП: {e}', 75)
            print(f'[Авто] Ошибка ЦАФАП: {e}')

        send_progress(session_id, '✓ Автозагрузка завершена!', 100, status='done',
                       data={'auto': True})

    except Exception as e:
        send_progress(session_id, f'Ошибка автозагрузки: {e}', -1, status='error')
        print(f'[Авто] Ошибка: {e}')
    finally:
        auto_download_state['active_session'] = None


# ── Существующие роуты (файлы, прогресс, ошибки) ──

@app.route('/api/upload', methods=['POST'])
def upload_file():
    """Загрузка Excel-файла и запуск обработки."""
    if 'file' not in request.files:
        return jsonify({'error': 'Файл не выбран'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Файл не выбран'}), 400

    if not file.filename.endswith('.xlsx'):
        return jsonify({'error': 'Файл должен быть в формате .xlsx'}), 400

    os.makedirs('uploads', exist_ok=True)
    filepath = os.path.join('uploads', file.filename)
    file.save(filepath)

    filename = file.filename
    if filename.startswith('ОИВ'):
        file_type = 'portal'
    elif filename.startswith('Нарушения'):
        file_type = 'cafap'
    else:
        return jsonify({
            'error': 'Имя файла должно начинаться с "ОИВ..." (Портал) или "Нарушения за..." (ЦАФАП)'
        }), 400

    session_id = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{filename}"
    stop_flags[session_id] = False

    thread = threading.Thread(
        target=process_file,
        args=(filepath, file_type, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({
        'success': True,
        'session_id': session_id,
        'file_type': file_type,
        'filename': filename
    })


@app.route('/api/stop/<session_id>', methods=['POST'])
def stop_processing(session_id):
    """Остановить обработку."""
    stop_flags[session_id] = True
    return jsonify({'success': True, 'message': 'Остановка запрошена'})


def process_file(filepath: str, file_type: str, session_id: str):
    """Фоновая обработка файла."""
    def progress_cb(message, percent):
        send_progress(session_id, message, percent)

    def stop_check():
        return stop_flags.get(session_id, False)

    try:
        send_progress(session_id, 'Получение данных о видах проблем...', 2)
        issues = IssueData()
        issue_dict = issues.create_dict_data()
        send_progress(session_id, '✓ Виды проблем получены', 5)

        send_progress(session_id, 'Получение данных об округах...', 7)
        areas = AreaDataBase()
        area_dict = areas.create_areas_dict()
        send_progress(session_id, '✓ Данные об округах получены', 10)

        send_progress(session_id, 'Получение данных о районах...', 12)
        districts = DistrictDataBase()
        district_dict = districts.create_districts_dict()
        send_progress(session_id, '✓ Данные о районах получены', 15)

        if file_type == 'portal':
            uploader = UploadPortalToDocs(
                file_path=filepath,
                issue_dict=issue_dict,
                area_dict=area_dict,
                district_dict=district_dict,
                needed_columns=settings.PORTAL_NEEDED_COLUMNS,
                ticket_loader_cls=PortalTicketData,
                progress_callback=progress_cb,
                stop_check=stop_check
            )
            result = uploader.upload_tickets(filename='ОИВ', id_col_name='Номер сообщения')
        else:
            uploader = UploadCafapToDocs(
                file_path=filepath,
                issue_dict=issue_dict,
                area_dict=area_dict,
                district_dict=district_dict,
                needed_columns=settings.CAFAP_NEEDED_COLUMNS,
                ticket_loader_cls=CafapTicketData,
                progress_callback=progress_cb,
                stop_check=stop_check
            )
            result = uploader.upload_tickets(filename='ЦАФАП', id_col_name='ID предписания')

        send_progress(session_id, 'Обработка завершена!', 100, status='done', data=result)

        if result.get('errors'):
            error_sessions[session_id] = {
                'errors': result['errors'],
                'file_type': file_type,
                'columns': result['errors'][0].get('columns', []),
            }

    except AuthError as err:
        send_progress(session_id, f'Ошибка авторизации: {err}', -1, status='error')
    except Exception as err:
        send_progress(session_id, f'Ошибка: {err}', -1, status='error')
    finally:
        stop_flags.pop(session_id, None)
        # Удаляем файл только если это была ручная загрузка (drag&drop), не из кеша
        if not session_id.startswith('cache_'):
            try:
                os.remove(filepath)
            except Exception:
                pass


@app.route('/api/progress/<session_id>')
def progress_stream(session_id):
    """SSE-стрим прогресса."""
    def generate():
        q = get_or_create_queue(session_id)
        while True:
            try:
                message = q.get(timeout=120)
                yield f"data: {message}\n\n"
                parsed = json.loads(message)
                if parsed.get('status') in ('done', 'error'):
                    break
            except queue.Empty:
                yield f"data: {json.dumps({'message': 'keep-alive', 'status': 'ping'})}\n\n"

        if session_id in progress_queues:
            del progress_queues[session_id]

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )


@app.route('/api/errors/<session_id>')
def get_errors(session_id):
    """Получить ошибочные строки для редактирования."""
    session = error_sessions.get(session_id)
    if not session:
        return jsonify({'error': 'Сессия не найдена'}), 404
    return jsonify(session)


@app.route('/api/errors/<session_id>/export')
def export_errors_xlsx(session_id):
    """Выгрузить ошибочные строки в xlsx."""
    session = error_sessions.get(session_id)
    if not session:
        return jsonify({'error': 'Сессия не найдена'}), 404

    rows = []
    for err in session['errors']:
        row = err.get('row_data', {})
        row['_Ошибка'] = err.get('error', '')
        rows.append(row)

    df = pd.DataFrame(rows)
    os.makedirs('tmp', exist_ok=True)
    filepath = os.path.join('tmp', f'errors_{session_id[:14]}.xlsx')
    df.to_excel(filepath, index=False)
    return send_file(filepath, as_attachment=True, download_name='ошибки.xlsx')


@app.route('/api/errors/<session_id>/retry', methods=['POST'])
def retry_errors(session_id):
    """Повторно создать заявки с исправленными данными."""
    session = error_sessions.get(session_id)
    if not session:
        return jsonify({'error': 'Сессия не найдена'}), 404

    edited_rows = request.json.get('rows', [])
    if not edited_rows:
        return jsonify({'error': 'Нет данных для повторной отправки'}), 400

    file_type = session.get('file_type', 'portal')

    new_session_id = f"retry_{datetime.now().strftime('%Y%m%d%H%M%S')}"

    thread = threading.Thread(
        target=retry_process,
        args=(edited_rows, file_type, new_session_id, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({
        'success': True,
        'session_id': new_session_id
    })


def retry_process(rows: list, file_type: str, session_id: str, original_session_id: str):
    """Повторная обработка исправленных строк."""
    from pandas_excel import PortalExcelToSeries, CafapExcelToSeries
    from auth import CafapAuth

    def progress_cb(message, percent):
        send_progress(session_id, message, percent)

    try:
        send_progress(session_id, 'Получение справочников...', 5)
        issues = IssueData()
        issue_dict = issues.create_dict_data()

        areas = AreaDataBase()
        area_dict = areas.create_areas_dict()

        districts = DistrictDataBase()
        district_dict = districts.create_districts_dict()

        token = get_token()
        headers = settings.PORTAL.get('headers').copy()
        headers['Authorization'] = token

        cafap_session = None
        if file_type == 'cafap':
            cafap_session = CafapAuth()

        total = len(rows)
        created = 0
        new_errors = []

        send_progress(session_id, f'Повторная отправка {total} заявок...', 10)

        for idx, row_data in enumerate(rows):
            try:
                series = pd.Series(row_data)

                for col in series.index:
                    val = series[col]
                    if isinstance(val, str):
                        try:
                            parsed = pd.to_datetime(val)
                            if parsed is not pd.NaT:
                                series[col] = parsed
                        except (ValueError, TypeError):
                            pass

                if file_type == 'portal':
                    converter = PortalExcelToSeries(
                        series, area_dict=area_dict,
                        district_dict=district_dict, issue_dict=issue_dict
                    )
                else:
                    converter = CafapExcelToSeries(
                        series, area_dict=area_dict,
                        district_dict=district_dict, issue_dict=issue_dict,
                        session=cafap_session
                    )

                data = converter.create_data()

                from http import HTTPStatus
                import requests
                response = requests.post(
                    'https://esmc.info/tickets-docs/api/v1/ticket/docs/',
                    headers=headers,
                    json=data
                )

                id_col = 'Номер сообщения' if file_type == 'portal' else 'ID предписания'
                ticket_id = row_data.get(id_col, f'#{idx+1}')

                if response.status_code != HTTPStatus.CREATED:
                    try:
                        error_body = response.text[:300]
                    except Exception:
                        error_body = ''
                    raise Exception(f'Код {response.status_code}. {error_body}')

                created += 1
                percent = int((idx + 1) / total * 100)
                send_progress(session_id, f'✓ {idx+1}/{total}) Заявка {ticket_id} создана!', percent)

            except Exception as err:
                row_copy = dict(row_data)
                new_errors.append({
                    'index': idx + 1,
                    'id': row_data.get('Номер сообщения', row_data.get('ID предписания', str(idx+1))),
                    'error': str(err),
                    'row_data': row_copy,
                    'columns': list(row_data.keys())
                })
                percent = int((idx + 1) / total * 100)
                send_progress(session_id, f'✗ {idx+1}/{total}) Ошибка: {err}', percent)

        result = {'total': total, 'created': created, 'errors': new_errors}

        if new_errors:
            error_sessions[original_session_id] = {
                'errors': new_errors,
                'file_type': file_type,
                'columns': new_errors[0].get('columns', []),
            }
        else:
            error_sessions.pop(original_session_id, None)

        send_progress(session_id, 'Готово!', 100, status='done', data=result)

    except Exception as err:
        send_progress(session_id, f'Ошибка: {err}', -1, status='error')


# ── Кеш скачанных файлов ──

@app.route('/api/cached-files')
def list_cached_files():
    """Список скачанных файлов в папке uploads."""
    upload_dir = os.path.join(BASE_DIR, 'uploads')
    if not os.path.exists(upload_dir):
        return jsonify({'files': []})

    files = []
    for fname in sorted(os.listdir(upload_dir), reverse=True):
        if not fname.endswith('.xlsx'):
            continue
        fpath = os.path.join(upload_dir, fname)
        stat = os.stat(fpath)
        file_type = 'portal' if fname.startswith('ОИВ') else 'cafap' if fname.startswith('Нарушения') else 'unknown'
        files.append({
            'filename': fname,
            'size': stat.st_size,
            'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%d.%m.%Y %H:%M'),
            'type': file_type,
        })

    return jsonify({'files': files})


@app.route('/api/cached-files/upload', methods=['POST'])
def upload_cached_file():
    """Отправить кешированный файл в ДОКС."""
    data = request.json
    filename = data.get('filename', '')

    if not filename:
        return jsonify({'error': 'Не указан файл'}), 400

    filepath = os.path.join(BASE_DIR, 'uploads', filename)
    if not os.path.exists(filepath):
        return jsonify({'error': 'Файл не найден'}), 404

    file_type = 'portal' if filename.startswith('ОИВ') else 'cafap'
    session_id = f"cache_{datetime.now().strftime('%Y%m%d%H%M%S')}_{filename}"
    stop_flags[session_id] = False

    thread = threading.Thread(
        target=process_file,
        args=(filepath, file_type, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({
        'success': True,
        'session_id': session_id,
        'file_type': file_type,
        'filename': filename
    })


@app.route('/api/cached-files/delete', methods=['POST'])
def delete_cached_file():
    """Удалить файл из кеша."""
    data = request.json
    filename = data.get('filename', '')
    filepath = os.path.join(BASE_DIR, 'uploads', filename)

    if os.path.exists(filepath):
        try:
            os.remove(filepath)
            return jsonify({'success': True})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    return jsonify({'error': 'Файл не найден'}), 404


@app.route('/api/cached-files/upload-all', methods=['POST'])
def upload_all_cached():
    """Загрузить все файлы из кеша в ДОКС последовательно."""
    upload_dir = os.path.join(BASE_DIR, 'uploads')
    if not os.path.exists(upload_dir):
        return jsonify({'error': 'Нет файлов'}), 400

    files = []
    for fname in sorted(os.listdir(upload_dir)):
        if fname.endswith('.xlsx') and (fname.startswith('ОИВ') or fname.startswith('Нарушения')):
            ftype = 'portal' if fname.startswith('ОИВ') else 'cafap'
            files.append({'filename': fname, 'type': ftype,
                          'path': os.path.join(upload_dir, fname)})

    if not files:
        return jsonify({'error': 'Нет файлов для загрузки'}), 400

    session_id = f"all_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    stop_flags[session_id] = False

    thread = threading.Thread(
        target=_upload_all_process,
        args=(files, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({'success': True, 'session_id': session_id, 'count': len(files)})


def _upload_all_process(files: list, session_id: str):
    """Последовательная загрузка всех файлов в ДОКС."""
    try:
        total = len(files)
        for idx, finfo in enumerate(files):
            if stop_flags.get(session_id, False):
                send_progress(session_id, '⏹ Остановлено', -1, status='done',
                              data={'uploaded': idx})
                return

            fname = finfo['filename']
            ftype = finfo['type']
            fpath = finfo['path']
            pct = int((idx / total) * 100)
            send_progress(session_id, f'📤 [{idx+1}/{total}] Загрузка {fname}...', pct)

            try:
                _upload_file_to_docs(fpath, ftype, session_id)
            except Exception as e:
                send_progress(session_id, f'✗ Ошибка {fname}: {e}', pct)

        send_progress(session_id, f'✓ Все файлы загружены ({total} шт)', 100,
                       status='done', data={'uploaded': total})
    except Exception as e:
        send_progress(session_id, f'Ошибка: {e}', -1, status='error')
    finally:
        stop_flags.pop(session_id, None)


@app.route('/api/export-logs', methods=['POST'])
def export_logs_xlsx():
    """Экспорт логов в Excel."""
    data = request.json
    lines = data.get('lines', [])

    if not lines:
        return jsonify({'error': 'Нет логов для экспорта'}), 400

    rows = []
    for line in lines:
        rows.append({'Лог': line})

    df = pd.DataFrame(rows)
    os.makedirs('tmp', exist_ok=True)
    filepath = os.path.join('tmp', f"logs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")
    df.to_excel(filepath, index=False, sheet_name='Логи')
    return send_file(filepath, as_attachment=True,
                      download_name=f"логи_{datetime.now().strftime('%d.%m.%Y_%H%M')}.xlsx")


if __name__ == '__main__':
    # Подключаем ручной загрузчик (вторая страница)
    try:
        from manual_routes import manual_bp
        app.register_blueprint(manual_bp)
        print('[manual_routes] Blueprint подключен!')
    except Exception as e:
        print(f'[manual_routes] ОШИБКА: {e}')

    # Загружаем сохранённые настройки автозагрузки
    _load_auto_settings()

    port = 5000
    print(f'\n  MIMI Parser — веб-интерфейс')
    print(f'  Откройте в браузере: http://localhost:{port}\n')

    webbrowser.open(f'http://localhost:{port}')

    app.run(host='127.0.0.1', port=port, debug=False, threaded=True)
