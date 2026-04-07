"""
Blueprint: управление кешем скачанных файлов.

Роуты:
    GET  /api/cached-files             — список файлов
    POST /api/cached-files/upload      — загрузить один файл в ДОКС
    POST /api/cached-files/upload-all  — загрузить все
    POST /api/cached-files/delete      — удалить файл
"""

import os
import threading
from datetime import datetime

from flask import Blueprint, request, jsonify

from core.progress import pm

cache_bp = Blueprint('cache', __name__)


def _get_upload_dir():
    from app import BASE_DIR
    return os.path.join(BASE_DIR, 'uploads')


@cache_bp.route('/api/cached-files')
def list_cached_files():
    upload_dir = _get_upload_dir()
    if not os.path.exists(upload_dir):
        return jsonify({'files': []})

    files = []
    for fname in sorted(os.listdir(upload_dir), reverse=True):
        if not fname.endswith('.xlsx'):
            continue
        fpath = os.path.join(upload_dir, fname)
        stat = os.stat(fpath)
        ftype = 'portal' if fname.startswith('ОИВ') else 'cafap' if fname.startswith('Нарушения') else 'unknown'
        files.append({
            'filename': fname,
            'size': stat.st_size,
            'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%d.%m.%Y %H:%M'),
            'type': ftype,
        })

    return jsonify({'files': files})


@cache_bp.route('/api/cached-files/upload', methods=['POST'])
def upload_cached_file():
    data = request.json
    filename = data.get('filename', '')

    if not filename:
        return jsonify({'error': 'Не указан файл'}), 400

    filepath = os.path.join(_get_upload_dir(), filename)
    if not os.path.exists(filepath):
        return jsonify({'error': 'Файл не найден'}), 404

    file_type = 'portal' if filename.startswith('ОИВ') else 'cafap'
    session_id = pm.create_session(f'cache_{file_type}')

    thread = threading.Thread(
        target=_upload_file_to_docs,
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


@cache_bp.route('/api/cached-files/delete', methods=['POST'])
def delete_cached_file():
    data = request.json
    filename = data.get('filename', '')
    filepath = os.path.join(_get_upload_dir(), filename)

    if os.path.exists(filepath):
        try:
            os.remove(filepath)
            return jsonify({'success': True})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    return jsonify({'error': 'Файл не найден'}), 404


@cache_bp.route('/api/cached-files/upload-all', methods=['POST'])
def upload_all_cached():
    upload_dir = _get_upload_dir()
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

    session_id = pm.create_session('upload_all')

    thread = threading.Thread(
        target=_upload_all_process,
        args=(files, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({'success': True, 'session_id': session_id, 'count': len(files)})


# ── Фоновые функции ──

def _upload_file_to_docs(filepath, file_type, session_id):
    """Загрузка одного файла в ДОКС."""
    import settings
    from services.data import IssueData, CafapTicketData, PortalTicketData
    from core.db import AreaDataBase, DistrictDataBase
    from services.upload import UploadPortalToDocs, UploadCafapToDocs

    progress_cb, stop_check = pm.make_callbacks(session_id)

    try:
        issues = IssueData()
        issue_dict = issues.create_dict_data()
        areas = AreaDataBase()
        area_dict = areas.create_areas_dict()
        districts = DistrictDataBase()
        district_dict = districts.create_districts_dict()

        if file_type == 'portal':
            uploader = UploadPortalToDocs(
                file_path=filepath, issue_dict=issue_dict,
                area_dict=area_dict, district_dict=district_dict,
                needed_columns=settings.PORTAL_NEEDED_COLUMNS,
                ticket_loader_cls=PortalTicketData,
                progress_callback=progress_cb, stop_check=stop_check
            )
            uploader.upload_tickets(filename='ОИВ', id_col_name='Номер сообщения')
        else:
            uploader = UploadCafapToDocs(
                file_path=filepath, issue_dict=issue_dict,
                area_dict=area_dict, district_dict=district_dict,
                needed_columns=settings.CAFAP_NEEDED_COLUMNS,
                ticket_loader_cls=CafapTicketData,
                progress_callback=progress_cb, stop_check=stop_check
            )
            uploader.upload_tickets(filename='ЦАФАП', id_col_name='ID предписания')
    except Exception as e:
        pm.send(session_id, f'Ошибка: {e}', -1, status='error')


def _upload_all_process(files, session_id):
    try:
        total = len(files)
        for idx, finfo in enumerate(files):
            if pm.is_stopped(session_id):
                pm.send(session_id, '⏹ Остановлено', -1, status='done',
                        data={'uploaded': idx})
                return

            fname = finfo['filename']
            ftype = finfo['type']
            fpath = finfo['path']
            pct = int((idx / total) * 100)
            pm.send(session_id, f'📤 [{idx+1}/{total}] Загрузка {fname}...', pct)

            try:
                _upload_file_to_docs(fpath, ftype, session_id)
            except Exception as e:
                pm.send(session_id, f'✗ Ошибка {fname}: {e}', pct)

        pm.send(session_id, f'✓ Все файлы загружены ({total} шт)', 100,
                status='done', data={'uploaded': total})
    except Exception as e:
        pm.send(session_id, f'Ошибка: {e}', -1, status='error')
