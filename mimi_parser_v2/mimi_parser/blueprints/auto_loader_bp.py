"""
Blueprint: автозагрузчик — upload файлов, скачивание отчётов, автотаймер.

Роуты:
    GET  /                      — главная страница
    POST /api/upload            — загрузка Excel и обработка
    POST /api/download          — скачать отчёт с Портала/ЦАФАП
    POST /api/auto-download     — настройка автозагрузки
    POST /api/export-logs       — экспорт логов в xlsx
"""

import os
import json
import threading
from datetime import datetime, timedelta

import pandas as pd
from flask import Blueprint, render_template, request, jsonify, send_file

import settings
from core.progress import pm
from core.auth import get_token
from core.db import AreaDataBase, DistrictDataBase
from core.exceptions import AuthError
from services.data import IssueData, CafapTicketData, PortalTicketData
from services.upload import UploadPortalToDocs, UploadCafapToDocs

auto_loader_bp = Blueprint('auto_loader', __name__)

# ── Автозагрузка — состояние ──

_auto_state = {
    'enabled': False,
    'interval_minutes': 60,
    'schedule_time': None,
    'mode': 'interval',
    'auto_upload': False,
    'timer': None,
    'active_session': None,
}


def _settings_path():
    from app import BASE_DIR
    return os.path.join(BASE_DIR, 'data', 'auto_settings.json')


def load_auto_settings():
    """Загружает настройки и запускает таймер если enabled."""
    try:
        path = _settings_path()
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            _auto_state.update({
                'enabled': saved.get('enabled', False),
                'interval_minutes': saved.get('interval_minutes', 60),
                'schedule_time': saved.get('schedule_time'),
                'mode': saved.get('mode', 'interval'),
                'auto_upload': saved.get('auto_upload', False),
            })
            if _auto_state['enabled']:
                _start_timer()
    except Exception:
        pass


def _save_auto_settings():
    try:
        path = _settings_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({k: _auto_state[k] for k in
                       ('enabled', 'interval_minutes', 'schedule_time', 'mode', 'auto_upload')},
                      f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_auto_state():
    return {
        'enabled': _auto_state['enabled'],
        'interval_minutes': _auto_state['interval_minutes'],
        'schedule_time': _auto_state['schedule_time'],
        'mode': _auto_state['mode'],
        'auto_upload': _auto_state['auto_upload'],
        'active_session': _auto_state.get('active_session'),
    }


# ── Роуты ──

@auto_loader_bp.route('/')
def index():
    return render_template('index.html')


@auto_loader_bp.route('/api/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'Файл не выбран'}), 400

    file = request.files['file']
    if file.filename == '' or not file.filename.endswith('.xlsx'):
        return jsonify({'error': 'Файл должен быть .xlsx'}), 400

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
            'error': 'Имя файла должно начинаться с "ОИВ..." или "Нарушения за..."'
        }), 400

    session_id = pm.create_session(f'upload_{file_type}')

    thread = threading.Thread(
        target=_process_file,
        args=(filepath, file_type, session_id, True),
        daemon=True
    )
    thread.start()

    return jsonify({
        'success': True,
        'session_id': session_id,
        'file_type': file_type,
        'filename': filename
    })


@auto_loader_bp.route('/api/download', methods=['POST'])
def download_report():
    data = request.json
    source = data.get('source')
    period = data.get('period')
    date_from = data.get('date_from')
    date_to = data.get('date_to')
    auto_upload = data.get('auto_upload', False)

    if source not in ('portal', 'cafap'):
        return jsonify({'error': 'Укажите источник: portal или cafap'}), 400

    today = datetime.now()
    dates = []

    if period == 'today':
        dates = [today.strftime('%d.%m.%Y')]
    elif period == 'yesterday':
        dates = [(today - timedelta(days=1)).strftime('%d.%m.%Y')]
    elif period == 'week':
        dates = [(today - timedelta(days=i)).strftime('%d.%m.%Y') for i in range(6, -1, -1)]
    elif period == 'custom' and date_from and date_to:
        dt = datetime.strptime(date_from, '%d.%m.%Y')
        dt_end = datetime.strptime(date_to, '%d.%m.%Y')
        while dt <= dt_end:
            dates.append(dt.strftime('%d.%m.%Y'))
            dt += timedelta(days=1)
    else:
        dates = [today.strftime('%d.%m.%Y')]

    session_id = pm.create_session(f'dl_{source}')

    thread = threading.Thread(
        target=_download_process,
        args=(source, dates, auto_upload, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({'success': True, 'session_id': session_id, 'source': source, 'dates': dates})


@auto_loader_bp.route('/api/auto-download', methods=['POST'])
def set_auto_download():
    data = request.json
    _auto_state['enabled'] = data.get('enabled', False)
    _auto_state['interval_minutes'] = data.get('interval_minutes', 60)
    _auto_state['schedule_time'] = data.get('schedule_time')
    _auto_state['mode'] = data.get('mode', 'interval')
    _auto_state['auto_upload'] = data.get('auto_upload', False)

    if _auto_state.get('timer'):
        _auto_state['timer'].cancel()
        _auto_state['timer'] = None

    _save_auto_settings()

    if _auto_state['enabled']:
        _start_timer()
        mode = _auto_state['mode']
        desc = f"каждые {_auto_state['interval_minutes']} мин" if mode == 'interval' else f"в {_auto_state['schedule_time']}"
        upload_txt = ' + загрузка в ДОКС' if _auto_state['auto_upload'] else ''
        return jsonify({'success': True, 'message': f'Автозагрузка включена: {desc}{upload_txt}'})
    else:
        return jsonify({'success': True, 'message': 'Автозагрузка выключена'})


@auto_loader_bp.route('/api/export-logs', methods=['POST'])
def export_logs_xlsx():
    data = request.json
    lines = data.get('lines', [])
    if not lines:
        return jsonify({'error': 'Нет логов'}), 400

    df = pd.DataFrame([{'Лог': l} for l in lines])
    os.makedirs('tmp', exist_ok=True)
    filepath = os.path.join('tmp', f"logs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")
    df.to_excel(filepath, index=False, sheet_name='Логи')
    return send_file(filepath, as_attachment=True,
                     download_name=f"логи_{datetime.now().strftime('%d.%m.%Y_%H%M')}.xlsx")


# ── Фоновые процессы ──

def _process_file(filepath, file_type, session_id, delete_after=False):
    progress_cb, stop_check = pm.make_callbacks(session_id)

    try:
        progress_cb('Получение справочников...', 2)
        issues = IssueData()
        issue_dict = issues.create_dict_data()
        progress_cb('✓ Виды проблем получены', 5)

        areas = AreaDataBase()
        area_dict = areas.create_areas_dict()
        districts = DistrictDataBase()
        district_dict = districts.create_districts_dict()
        progress_cb('✓ Справочники загружены', 15)

        if file_type == 'portal':
            uploader = UploadPortalToDocs(
                file_path=filepath, issue_dict=issue_dict,
                area_dict=area_dict, district_dict=district_dict,
                needed_columns=settings.PORTAL_NEEDED_COLUMNS,
                ticket_loader_cls=PortalTicketData,
                progress_callback=progress_cb, stop_check=stop_check
            )
            result = uploader.upload_tickets(filename='ОИВ', id_col_name='Номер сообщения')
        else:
            uploader = UploadCafapToDocs(
                file_path=filepath, issue_dict=issue_dict,
                area_dict=area_dict, district_dict=district_dict,
                needed_columns=settings.CAFAP_NEEDED_COLUMNS,
                ticket_loader_cls=CafapTicketData,
                progress_callback=progress_cb, stop_check=stop_check
            )
            result = uploader.upload_tickets(filename='ЦАФАП', id_col_name='ID предписания')

        pm.send(session_id, 'Обработка завершена!', 100, status='done', data=result)

        # Сохраняем ошибки
        if result.get('errors'):
            from blueprints.errors_bp import save_error_session
            save_error_session(session_id, result['errors'], file_type)

    except AuthError as err:
        pm.send(session_id, f'Ошибка авторизации: {err}', -1, status='error')
    except Exception as err:
        pm.send(session_id, f'Ошибка: {err}', -1, status='error')
    finally:
        if delete_after:
            try:
                os.remove(filepath)
            except Exception:
                pass


def _download_process(source, dates, auto_upload, session_id):
    downloaded = []
    try:
        total = len(dates)
        for idx, date_str in enumerate(dates):
            if pm.is_stopped(session_id):
                pm.send(session_id, '⏹ Остановлено', -1, status='done',
                        data={'downloaded': len(downloaded), 'files': downloaded})
                return

            pct = int((idx / total) * 80)
            pm.send(session_id, f'📥 Скачивание {source.upper()} за {date_str}... ({idx+1}/{total})', pct)

            filepath = None
            try:
                if source == 'portal':
                    from services.portal_downloader import PortalDownloader
                    dl = PortalDownloader(login='shakirov_6732', password='#6#215Mario!#')
                    filepath = dl.download_portal_report(date_str=date_str, save_dir='uploads')
                else:
                    from services.cafap_downloader import CafapDownloader
                    dl = CafapDownloader()
                    filepath = dl.download_cafap_report(date_str=date_str, save_dir='uploads')
            except Exception as e:
                pm.send(session_id, f'✗ Ошибка {source} за {date_str}: {e}', pct)

            if filepath:
                downloaded.append(filepath)
                pm.send(session_id, f'✓ Скачан: {os.path.basename(filepath)}', pct + 5)

        if not downloaded:
            pm.send(session_id, 'Не удалось скачать ни одного файла', 100, status='done',
                    data={'downloaded': 0, 'files': []})
            return

        if auto_upload:
            pm.send(session_id, f'📤 Загрузка {len(downloaded)} файлов в ДОКС...', 85)
            for fidx, fpath in enumerate(downloaded):
                if pm.is_stopped(session_id):
                    break
                fname = os.path.basename(fpath)
                ftype = 'portal' if fname.startswith('ОИВ') else 'cafap'
                pm.send(session_id, f'📤 Загрузка: {fname}...', 85 + int((fidx / len(downloaded)) * 15))
                try:
                    _process_file(fpath, ftype, session_id, delete_after=False)
                except Exception as e:
                    pm.send(session_id, f'✗ Ошибка загрузки {fname}: {e}', -1)

        pm.send(session_id, f'✓ Готово! Скачано: {len(downloaded)}', 100, status='done',
                data={'downloaded': len(downloaded),
                      'files': [os.path.basename(f) for f in downloaded],
                      'auto_uploaded': auto_upload})

    except Exception as e:
        pm.send(session_id, f'Ошибка: {e}', -1, status='error')


# ── Таймер автозагрузки ──

def _start_timer():
    if not _auto_state['enabled']:
        return
    mode = _auto_state['mode']
    if mode == 'interval':
        delay = _auto_state['interval_minutes'] * 60
    elif mode == 'schedule':
        sched = _auto_state.get('schedule_time', '09:00')
        try:
            now = datetime.now()
            target = datetime.strptime(f"{now.strftime('%Y-%m-%d')} {sched}", '%Y-%m-%d %H:%M')
            if target <= now:
                target += timedelta(days=1)
            delay = (target - now).total_seconds()
        except Exception:
            delay = 3600
    else:
        return

    t = threading.Timer(delay, _auto_tick)
    t.daemon = True
    t.start()
    _auto_state['timer'] = t


def _auto_tick():
    if not _auto_state['enabled']:
        return
    today = datetime.now().strftime('%d.%m.%Y')
    auto_upload = _auto_state.get('auto_upload', False)
    session_id = pm.create_session('auto')
    _auto_state['active_session'] = session_id

    thread = threading.Thread(
        target=_auto_both, args=(today, auto_upload, session_id), daemon=True
    )
    thread.start()
    _start_timer()


def _auto_both(date_str, auto_upload, session_id):
    try:
        pm.send(session_id, f'🔄 Автозагрузка за {date_str}...', 5)

        for source in ('portal', 'cafap'):
            pm.send(session_id, f'📥 Скачивание {source.upper()}...', 10 if source == 'portal' else 55)
            try:
                if source == 'portal':
                    from services.portal_downloader import PortalDownloader
                    dl = PortalDownloader(login='shakirov_6732', password='#6#215Mario!#')
                    fpath = dl.download_portal_report(date_str=date_str, save_dir='uploads')
                else:
                    from services.cafap_downloader import CafapDownloader
                    dl = CafapDownloader()
                    fpath = dl.download_cafap_report(date_str=date_str, save_dir='uploads')

                if fpath:
                    pm.send(session_id, f'✓ {source.upper()} скачан', 30 if source == 'portal' else 75)
                    if auto_upload:
                        ftype = 'portal' if source == 'portal' else 'cafap'
                        _process_file(fpath, ftype, session_id, delete_after=False)
                else:
                    pm.send(session_id, f'✗ {source.upper()}: не удалось скачать', 30 if source == 'portal' else 75)
            except Exception as e:
                pm.send(session_id, f'✗ {source.upper()}: {e}', -1)

        pm.send(session_id, '✓ Автозагрузка завершена!', 100, status='done', data={'auto': True})
    except Exception as e:
        pm.send(session_id, f'Ошибка автозагрузки: {e}', -1, status='error')
    finally:
        _auto_state['active_session'] = None
