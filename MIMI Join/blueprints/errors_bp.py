"""
Blueprint: ошибки загрузки — просмотр, экспорт, повтор.

Роуты:
    GET  /api/errors/<session_id>         — получить ошибки
    GET  /api/errors/<session_id>/export  — экспорт в xlsx
    POST /api/errors/<session_id>/retry   — повторная отправка
"""

import os
import threading
from datetime import datetime

import pandas as pd
from flask import Blueprint, request, jsonify, send_file

from core.progress import pm

errors_bp = Blueprint('errors', __name__)

# Хранилище ошибочных сессий (session_id → {errors, file_type, columns})
error_sessions: dict[str, dict] = {}


def save_error_session(session_id: str, errors: list, file_type: str):
    """Вызывается из loader-ов после завершения загрузки с ошибками."""
    if errors:
        error_sessions[session_id] = {
            'errors': errors,
            'file_type': file_type,
            'columns': errors[0].get('columns', []),
        }


@errors_bp.route('/api/errors/<session_id>')
def get_errors(session_id):
    session = error_sessions.get(session_id)
    if not session:
        return jsonify({'error': 'Сессия не найдена'}), 404
    return jsonify(session)


@errors_bp.route('/api/errors/<session_id>/export')
def export_errors_xlsx(session_id):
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


@errors_bp.route('/api/errors/<session_id>/retry', methods=['POST'])
def retry_errors(session_id):
    session = error_sessions.get(session_id)
    if not session:
        return jsonify({'error': 'Сессия не найдена'}), 404

    edited_rows = request.json.get('rows', [])
    if not edited_rows:
        return jsonify({'error': 'Нет данных для повторной отправки'}), 400

    file_type = session.get('file_type', 'portal')
    new_session_id = pm.create_session('retry')

    thread = threading.Thread(
        target=_retry_process,
        args=(edited_rows, file_type, new_session_id, session_id),
        daemon=True
    )
    thread.start()

    return jsonify({'success': True, 'session_id': new_session_id})


def _retry_process(rows, file_type, session_id, original_session_id):
    from http import HTTPStatus
    import requests
    import settings
    from core.auth import get_token, CafapAuth
    from core.db import AreaDataBase, DistrictDataBase
    from services.data import IssueData
    from services.excel_parser import PortalExcelToSeries, CafapExcelToSeries

    try:
        pm.send(session_id, 'Получение справочников...', 5)
        issues = IssueData()
        issue_dict = issues.create_dict_data()
        areas = AreaDataBase()
        area_dict = areas.create_areas_dict()
        districts = DistrictDataBase()
        district_dict = districts.create_districts_dict()

        token = get_token()
        headers = settings.PORTAL.get('headers').copy()
        headers['Authorization'] = token

        cafap_session = CafapAuth() if file_type == 'cafap' else None

        total = len(rows)
        created = 0
        new_errors = []

        pm.send(session_id, f'Повторная отправка {total} заявок...', 10)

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

                response = requests.post(
                    'https://esmc.info/tickets-docs/api/v1/ticket/docs/',
                    headers=headers, json=data
                )

                id_col = 'Номер сообщения' if file_type == 'portal' else 'ID предписания'
                ticket_id = row_data.get(id_col, f'#{idx+1}')

                if response.status_code != HTTPStatus.CREATED:
                    raise Exception(f'Код {response.status_code}. {response.text[:300]}')

                created += 1
                pct = int((idx + 1) / total * 100)
                pm.send(session_id, f'✓ {idx+1}/{total}) Заявка {ticket_id} создана!', pct)

            except Exception as err:
                new_errors.append({
                    'index': idx + 1,
                    'id': row_data.get('Номер сообщения', row_data.get('ID предписания', str(idx+1))),
                    'error': str(err),
                    'row_data': dict(row_data),
                    'columns': list(row_data.keys())
                })
                pct = int((idx + 1) / total * 100)
                pm.send(session_id, f'✗ {idx+1}/{total}) Ошибка: {err}', pct)

        result = {'total': total, 'created': created, 'errors': new_errors}

        if new_errors:
            error_sessions[original_session_id] = {
                'errors': new_errors,
                'file_type': file_type,
                'columns': new_errors[0].get('columns', []),
            }
        else:
            error_sessions.pop(original_session_id, None)

        pm.send(session_id, 'Готово!', 100, status='done', data=result)

    except Exception as err:
        pm.send(session_id, f'Ошибка: {err}', -1, status='error')
