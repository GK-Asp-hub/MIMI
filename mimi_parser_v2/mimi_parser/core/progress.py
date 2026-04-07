"""
Единый менеджер прогресса для всех модулей.

Заменяет:
- progress_queues + stop_flags + send_progress() из app.py
- tasks + tasks_lock из manual_routes.py

Использование:
    from core.progress import pm

    session_id = pm.create_session('upload_20250101')
    pm.send(session_id, 'Загрузка...', percent=50)
    pm.is_stopped(session_id)  # проверка стоп-флага
    pm.stop(session_id)        # остановить
    pm.stream(session_id)      # SSE-генератор для Flask Response
"""

import json
import queue
import threading
from datetime import datetime


class ProgressManager:
    def __init__(self):
        self._queues: dict[str, queue.Queue] = {}
        self._stop_flags: dict[str, bool] = {}
        self._lock = threading.Lock()

    def create_session(self, prefix: str = 'session') -> str:
        session_id = f"{prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
        with self._lock:
            self._queues[session_id] = queue.Queue()
            self._stop_flags[session_id] = False
        return session_id

    def register_session(self, session_id: str) -> None:
        """Регистрирует сессию с заданным ID (для совместимости)."""
        with self._lock:
            if session_id not in self._queues:
                self._queues[session_id] = queue.Queue()
            self._stop_flags[session_id] = False

    def send(self, session_id: str, message: str, percent: int = -1,
             status: str = 'progress', data: dict = None) -> None:
        with self._lock:
            q = self._queues.get(session_id)
        if q is None:
            return

        payload = {
            'message': message,
            'percent': percent,
            'status': status,
        }
        if data:
            payload['data'] = data
        q.put(json.dumps(payload, ensure_ascii=False))

    def stop(self, session_id: str) -> None:
        with self._lock:
            self._stop_flags[session_id] = True

    def is_stopped(self, session_id: str) -> bool:
        with self._lock:
            return self._stop_flags.get(session_id, False)

    def stream(self, session_id: str):
        """SSE-генератор. Использовать в Flask Response(stream(), mimetype='text/event-stream')."""
        with self._lock:
            q = self._queues.get(session_id)
        if q is None:
            q = queue.Queue()
            with self._lock:
                self._queues[session_id] = q

        while True:
            try:
                message = q.get(timeout=120)
                yield f"data: {message}\n\n"
                parsed = json.loads(message)
                if parsed.get('status') in ('done', 'error'):
                    break
            except queue.Empty:
                yield f"data: {json.dumps({'message': 'keep-alive', 'status': 'ping'})}\n\n"

        self.cleanup(session_id)

    def cleanup(self, session_id: str) -> None:
        with self._lock:
            self._queues.pop(session_id, None)
            self._stop_flags.pop(session_id, None)

    def make_callbacks(self, session_id: str) -> tuple:
        """Возвращает (progress_callback, stop_check) для передачи в uploader-ы."""
        def progress_cb(message, percent=-1):
            self.send(session_id, message, percent)

        def stop_check():
            return self.is_stopped(session_id)

        return progress_cb, stop_check


# Глобальный экземпляр
pm = ProgressManager()
