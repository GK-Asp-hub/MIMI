"""
Blueprint: SSE-прогресс + стоп.

Роуты:
    GET  /api/progress/<session_id>       — SSE-стрим
    POST /api/progress/stop/<session_id>  — остановить
"""

from flask import Blueprint, Response, jsonify
from core.progress import pm

progress_bp = Blueprint('progress', __name__)


@progress_bp.route('/api/progress/<session_id>')
def progress_stream(session_id):
    return Response(
        pm.stream(session_id),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )


@progress_bp.route('/api/progress/stop/<session_id>', methods=['POST'])
def stop_processing(session_id):
    pm.stop(session_id)
    return jsonify({'success': True})
