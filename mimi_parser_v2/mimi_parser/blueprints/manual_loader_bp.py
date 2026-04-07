"""
Blueprint: ручной загрузчик заявок.

Роуты:
    GET  /manual                       — страница
    POST /api/manual/upload            — загрузить файл и начать обработку
    GET  /api/manual/status/<task_id>  — статус задачи (polling)
    POST /api/manual/cancel/<task_id>  — отмена
    GET  /api/manual/download/<task_id>— скачать результат
    GET  /api/manual/download_log/<fn> — скачать лог
"""

import csv
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime

import pandas as pd
from flask import Blueprint, render_template, request, jsonify, send_file, send_from_directory

from dictionaries.EXECUTORS import EXECUTORS
from dictionaries.USERS import USERS
from dictionaries.PRIORITY import PRIORITY
from dictionaries.AREA import AREA
from dictionaries.DISTRICT import DISTRICT
from dictionaries.ISSUE import ISSUE
from dictionaries.ODH1 import ODH1
from core.ticket_api import create_ticket as api_create_ticket
from core.auth import get_token

manual_bp = Blueprint('manual', __name__)

# ── BASE_DIR ──
if getattr(sys, 'frozen', False):
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── Конфиг ──
COL_ADDRESS         = "Адрес объекта"
COL_LAT             = "Широта"
COL_LON             = "Долгота"
COL_ADDRESS_DESC    = "Описание адреса"
COL_AREA            = "Округ"
COL_DISTRICT        = "Район"
COL_ODH             = "ОДХ"
COL_DESCRIPTION     = "Текст"
COL_ISSUE           = "Проблема"
COL_PRIORITY        = "Приоритет"
COL_COMPLETION_DATE = "Срок устранения"
COL_EXECUTORS       = "Исполнитель"
COL_RESULT_ID       = "ID заявки"

# ── Разрешённые пары ──
USE_ALLOWED_PAIRS = True
ALLOWED_PAIRS = {
    EXECUTORS["Направление ГМС"]:   USERS["Кустикова Ольга Олеговна"]["user_id"],
    EXECUTORS["Направление ЦАО"]:   USERS["Ежов Владимир Алексеевич"]["user_id"],
    EXECUTORS["Направление ТиНАО"]: USERS["Муныкин Олег Михайлович"]["user_id"],
    EXECUTORS["Северное направление"]: USERS["Щербанов Олег Сергеевич"]["user_id"],
    EXECUTORS["Направление САО"]:   USERS["Диндяев Вячеслав Михайлович"]["user_id"],
    EXECUTORS["Направление СЗАО"]:  USERS["Качикин Сергей Викторович"]["user_id"],
    EXECUTORS["Направление ЗАО"]:   USERS["Кострюков Артём Викторович"]["user_id"],
    EXECUTORS["Направление СВАО"]:  USERS["Бочков Сергей Васильевич"]["user_id"],
    EXECUTORS["Направление ЗелАО"]: USERS["Попов Сергей Витальевич"]["user_id"],
    EXECUTORS["Южное направление"]: USERS["Волков Захар Александрович"]["user_id"],
    EXECUTORS["Направление ЮАО"]:   USERS["Аксёнов Андрей Юрьевич"]["user_id"],
    EXECUTORS["Направление ЮЗАО"]:  USERS["Ананьев Виктор Алексеевич"]["user_id"],
    EXECUTORS["Направление ЮВАО"]:  USERS["Москалева Карина Евгеньевна"]["user_id"],
    EXECUTORS["Направление ВАО"]:   USERS["Наумов Илья Дмитриевич"]["user_id"],
}

# ── Хранилище задач ──
tasks      = {}
tasks_lock = threading.Lock()

# ── Дедупликация ──
PROCESSED_FILE = os.path.join(_BASE_DIR, "processed_rows.json")
processed_lock = threading.Lock()


def load_processed():
    with processed_lock:
        if os.path.exists(PROCESSED_FILE):
            try:
                with open(PROCESSED_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    return data if isinstance(data, dict) else {h: '' for h in data}
            except Exception:
                pass
    return {}


def save_processed(d):
    with processed_lock:
        with open(PROCESSED_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)


def add_to_processed(h, ticket_id):
    with processed_lock:
        data = {}
        if os.path.exists(PROCESSED_FILE):
            try:
                with open(PROCESSED_FILE, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                    data = raw if isinstance(raw, dict) else {x: '' for x in raw}
            except Exception:
                pass
        data[h] = str(ticket_id)
        with open(PROCESSED_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f)


def row_hash(row):
    key = "|".join([
        str(get_val(row, COL_ADDRESS, "")),
        str(get_val(row, COL_DESCRIPTION, "")),
        str(get_val(row, COL_EXECUTORS, "")),
    ])
    return hashlib.md5(key.encode('utf-8')).hexdigest()


# ── Парсинг ──

def parse_executors(executors_str):
    agents = []
    if not executors_str or pd.isna(executors_str):
        return agents
    for part in re.split(r'[,;]', str(executors_str)):
        part = part.strip()
        if not part:
            continue
        org_name = part.split(':')[0].strip()
        if org_name not in EXECUTORS:
            continue
        org_id = EXECUTORS[org_name]
        user_id = ALLOWED_PAIRS.get(org_id) if USE_ALLOWED_PAIRS else None
        if USE_ALLOWED_PAIRS and org_id not in ALLOWED_PAIRS:
            continue
        agents.append({"id": None, "user_id": user_id,
                        "agent_role_alias": "executor", "organization_id": org_id})
    return agents


def parse_lookup(val, lookup):
    if not val or pd.isna(val):
        return None
    for part in re.split(r'[,;]', str(val)):
        part = part.strip()
        if part and part in lookup:
            return lookup[part]
    return None


def convert_date(date_str):
    if not date_str:
        return None
    dt = datetime.strptime(str(date_str).strip(), '%d.%m.%Y %H:%M')
    return dt.strftime('%Y-%m-%dT%H:%M:%S+03:00')


def get_val(row, col, default=None):
    val = row.get(col)
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    return val


def build_payload(row, fixed_date=None):
    """Собирает payload. Возвращает (payload, error_msg)."""
    agents = parse_executors(get_val(row, COL_EXECUTORS))
    if not agents:
        return None, "Не указаны исполнители"

    area = parse_lookup(get_val(row, COL_AREA), AREA)
    if not area:
        return None, "Не указан округ"

    district = parse_lookup(get_val(row, COL_DISTRICT), DISTRICT)
    if not district:
        return None, "Не указан район"

    issue = parse_lookup(get_val(row, COL_ISSUE), ISSUE)
    if not issue:
        return None, "Не указана проблема"

    priority = parse_lookup(get_val(row, COL_PRIORITY), PRIORITY)
    if not priority:
        return None, "Не указан приоритет"

    odh = parse_lookup(get_val(row, COL_ODH), ODH1)
    date_str = fixed_date or get_val(row, COL_COMPLETION_DATE)

    payload = {
        "address_string":               str(get_val(row, COL_ADDRESS, "")),
        "address_coordinate_lat":       float(get_val(row, COL_LAT, 0)),
        "address_coordinate_lon":       float(get_val(row, COL_LON, 0)),
        "address_description":          str(get_val(row, COL_ADDRESS_DESC, "")),
        "area_id":                      area,
        "completion_required_date":     convert_date(date_str) if date_str else None,
        "description":                  str(get_val(row, COL_DESCRIPTION, "")),
        "district_id":                  district,
        "finish_date":                  None,
        "issue_id":                     issue,
        "mos_er_id":                    None,
        "mos_er_oiv_ko_resolution_id":  None,
        "mos_er_response_required_date": None,
        "mos_er_is_repeated_ticket":    False,
        "mos_er_is_arbiter_reassigned": False,
        "odh_id":                       odh,
        "priority_id":                  priority,
        "project_status_id":            None,
        "start_date":                   None,
        "status_alias":                 "new",
        "attachment":                   None,
        "agent":                        agents,
    }
    return payload, None


# ── Фоновая обработка ──

def process_task(task_id, df, start_row, batch_size, fixed_date, token, original_ext):
    with tasks_lock:
        task = tasks[task_id]

    logs_dir = os.path.join(_BASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    job_num = task.get("job_num", 1)
    run_num = task.get("run_num", 1)
    log_filename = f"log_задание{job_num}_запуск{run_num}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    log_path = os.path.join(logs_dir, log_filename)

    with open(log_path, 'w', newline='', encoding='utf-8-sig') as lf:
        csv.writer(lf, delimiter=';').writerow(['время', 'строка', 'результат', 'ID заявки', 'сообщение'])

    with tasks_lock:
        task["log_path"] = log_path
        task["log_filename"] = log_filename

    def write_log_row(*args):
        with open(log_path, 'a', newline='', encoding='utf-8-sig') as lf:
            csv.writer(lf, delimiter=';').writerow(args)

    try:
        df_batch = df.iloc[start_row: start_row + batch_size].copy()
        total = len(df_batch)

        with tasks_lock:
            task["total"] = total
            task["logs"].append(f"📂 Строк в файле: {len(df)}")
            task["logs"].append(f"📋 Обрабатываем строки {start_row}–{start_row + total - 1} ({total} шт.)")
            if fixed_date:
                task["logs"].append(f"📅 Фиксированный срок: {fixed_date}")

        if COL_RESULT_ID not in df_batch.columns:
            df_batch[COL_RESULT_ID] = ""

        processed = load_processed()
        ok = fail = 0
        t0 = time.time()

        for i, (index, row) in enumerate(df_batch.iterrows()):
            with tasks_lock:
                if task.get("cancel"):
                    task["logs"].append("⛔ Отменено пользователем")
                    break

            h = row_hash(row)
            if h in processed:
                with tasks_lock:
                    task["progress"] = i + 1
                    task["logs"].append(f"⏭ Строка {start_row + i + 1}: дубликат")
                    task["skip"] = task.get("skip", 0) + 1
                write_log_row(datetime.now().strftime('%H:%M:%S'), start_row + i + 1, 'ДУБЛЬ', processed.get(h, ''), '')
                continue

            t_row = time.time()
            payload, err_msg = build_payload(row, fixed_date)
            if payload is None:
                success, ticket_id, message = False, None, err_msg
            else:
                success, ticket_id, message = api_create_ticket(payload, token)
            elapsed = time.time() - t_row
            display_row = start_row + i + 1

            if success:
                df_batch.at[index, COL_RESULT_ID] = str(ticket_id)
                log = f"✅ Строка {display_row}: заявка #{ticket_id} ({elapsed:.2f} сек)"
                ok += 1
                add_to_processed(h, str(ticket_id))
                processed[h] = str(ticket_id)
                write_log_row(datetime.now().strftime('%H:%M:%S'), display_row, 'OK', ticket_id, '')
            else:
                df_batch.at[index, COL_RESULT_ID] = f"ОШИБКА: {message}"
                log = f"❌ Строка {display_row}: {message} ({elapsed:.2f} сек)"
                fail += 1
                write_log_row(datetime.now().strftime('%H:%M:%S'), display_row, 'ОШИБКА', '', message)

            with tasks_lock:
                task["progress"] = i + 1
                task["ok"] = ok
                task["fail"] = fail
                task["logs"].append(log)

            time.sleep(0.3)

        total_elapsed = time.time() - t0
        total_rows = ok + fail
        avg = total_elapsed / total_rows if total_rows > 0 else 0

        with tasks_lock:
            task["logs"] += [
                "", "━" * 45,
                f"✅ Создано:  {ok}",
                f"❌ Ошибок:  {fail}",
                f"⏭ Пропущено (дубли): {task.get('skip', 0)}",
                f"⏱  Время:   {total_elapsed:.1f} сек  (~{avg:.2f} сек/заявка)",
                "━" * 45,
            ]

        # Формируем результат
        df_full = df.copy()
        if COL_RESULT_ID not in df_full.columns:
            df_full[COL_RESULT_ID] = ""
        for idx in df_batch.index:
            df_full.at[idx, COL_RESULT_ID] = df_batch.at[idx, COL_RESULT_ID]

        output = io.BytesIO()
        if original_ext == '.csv':
            output.write(df_full.to_csv(sep=';', encoding='utf-8-sig', index=False).encode('utf-8-sig'))
            result_filename = "результат.csv"
        else:
            df_full.to_excel(output, index=False, engine='openpyxl')
            result_filename = "результат.xlsx"
        output.seek(0)

        with tasks_lock:
            task["result_bytes"] = output.getvalue()
            task["result_filename"] = result_filename
            task["status"] = "done"

    except Exception as e:
        with tasks_lock:
            task["logs"].append(f"💥 КРИТИЧЕСКАЯ ОШИБКА: {e}")
            task["logs"].append(traceback.format_exc())
            task["status"] = "error"


# ── Роуты ──

@manual_bp.route("/manual")
def manual_index():
    return render_template("manual.html")


@manual_bp.route("/api/manual/upload", methods=["POST"])
def upload():
    file = request.files.get("file")
    if not file or file.filename == "":
        return jsonify({"error": "Файл не выбран"}), 400

    fname = file.filename.lower()
    original_ext = '.csv' if fname.endswith('.csv') else '.xlsx' if fname.endswith(('.xlsx', '.xls')) else None
    if not original_ext:
        return jsonify({"error": "Поддерживаются .xlsx, .xls, .csv"}), 400

    start_row  = int(request.form.get("start_row", 0))
    batch_size = int(request.form.get("batch_size", 100))
    fixed_date = request.form.get("fixed_date", "").strip() or None
    token      = request.form.get("token", "").strip() or get_token()

    try:
        file_bytes = file.read()
        if original_ext == '.csv':
            df = pd.read_csv(io.BytesIO(file_bytes), sep=';', encoding='utf-8')
        else:
            df = pd.read_excel(io.BytesIO(file_bytes))
    except Exception as e:
        return jsonify({"error": f"Ошибка чтения файла: {e}"}), 400

    if start_row >= len(df):
        return jsonify({"error": f"Начальная строка ({start_row}) >= строк в файле ({len(df)})"}), 400

    task_id = str(uuid.uuid4())
    job_num = int(request.form.get("job_num", 1))
    run_num = int(request.form.get("run_num", 1))

    with tasks_lock:
        tasks[task_id] = {
            "status": "running", "progress": 0, "total": 0,
            "ok": 0, "fail": 0, "logs": [], "cancel": False,
            "result_bytes": None, "result_filename": None,
            "original_name": request.form.get("original_name", "task"),
            "job_num": job_num, "run_num": run_num,
            "log_path": None, "log_filename": None,
        }

    t = threading.Thread(
        target=process_task,
        args=(task_id, df, start_row, batch_size, fixed_date, token, original_ext),
        daemon=True,
    )
    t.start()

    return jsonify({"task_id": task_id, "total_rows": len(df)})


@manual_bp.route("/api/manual/status/<task_id>")
def task_status(task_id):
    with tasks_lock:
        task = tasks.get(task_id)
        if not task:
            return jsonify({"error": "Не найдено"}), 404
        return jsonify({
            "status": task["status"], "progress": task["progress"],
            "total": task["total"], "ok": task["ok"], "fail": task["fail"],
            "logs": task["logs"], "has_file": task["result_bytes"] is not None,
            "log_filename": task.get("log_filename", ""),
        })


@manual_bp.route("/api/manual/cancel/<task_id>", methods=["POST"])
def cancel_task(task_id):
    with tasks_lock:
        task = tasks.get(task_id)
        if task:
            task["cancel"] = True
    return jsonify({"ok": True})


@manual_bp.route("/api/manual/download_log/<filename>")
def download_log(filename):
    return send_from_directory(os.path.join(_BASE_DIR, "logs"), filename, as_attachment=True)


@manual_bp.route("/api/manual/download/<task_id>")
def download_result(task_id):
    with tasks_lock:
        task = tasks.get(task_id)
        if not task or not task["result_bytes"]:
            return "Файл не готов", 400
        file_bytes = task["result_bytes"]
        filename = task["result_filename"]

    return send_file(
        io.BytesIO(file_bytes), as_attachment=True,
        download_name=filename, mimetype="application/octet-stream",
    )
