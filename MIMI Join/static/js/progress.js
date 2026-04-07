/**
 * MIMI Parser — Единый SSE-клиент прогресса.
 *
 * Использование:
 *   const tracker = new ProgressTracker(sessionId, {
 *       onMessage: (msg, pct) => { ... },
 *       onDone:    (data) => { ... },
 *       onError:   (msg) => { ... },
 *   });
 *   tracker.start();
 *   tracker.stop();  // отправляет POST /api/progress/stop/<id>
 */

class ProgressTracker {
    constructor(sessionId, callbacks = {}) {
        this.sessionId = sessionId;
        this.onMessage = callbacks.onMessage || (() => {});
        this.onDone    = callbacks.onDone    || (() => {});
        this.onError   = callbacks.onError   || (() => {});
        this.onPing    = callbacks.onPing    || (() => {});
        this._source   = null;
    }

    start() {
        this._source = new EventSource(`/api/progress/${this.sessionId}`);

        this._source.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);

                if (data.status === 'ping') {
                    this.onPing();
                    return;
                }

                if (data.status === 'done') {
                    this.onDone(data.data || {}, data.message);
                    this.close();
                    return;
                }

                if (data.status === 'error') {
                    this.onError(data.message);
                    this.close();
                    return;
                }

                this.onMessage(data.message, data.percent, data.data);
            } catch (e) {
                console.error('SSE parse error:', e);
            }
        };

        this._source.onerror = () => {
            // SSE auto-reconnects; on permanent failure close
            setTimeout(() => {
                if (this._source && this._source.readyState === EventSource.CLOSED) {
                    this.onError('Соединение потеряно');
                }
            }, 5000);
        };
    }

    async stop() {
        try {
            await fetch(`/api/progress/stop/${this.sessionId}`, { method: 'POST' });
        } catch {}
        this.close();
    }

    close() {
        if (this._source) {
            this._source.close();
            this._source = null;
        }
    }
}


/**
 * Утилита: добавить строку лога в терминал.
 */
function appendLog(containerId, message, level) {
    const el = document.getElementById(containerId);
    if (!el) return;

    // Убираем placeholder
    const empty = el.querySelector('.log-empty');
    if (empty) empty.remove();

    const line = document.createElement('div');
    line.className = 'log-line';

    const timeSpan = document.createElement('span');
    timeSpan.className = 'log-time';
    timeSpan.textContent = new Date().toLocaleTimeString('ru', {
        hour: '2-digit', minute: '2-digit', second: '2-digit'
    });

    const msgSpan = document.createElement('span');
    msgSpan.className = `log-msg ${level || detectLevel(message)}`;
    msgSpan.textContent = message;

    line.appendChild(timeSpan);
    line.appendChild(msgSpan);
    el.appendChild(line);
    el.scrollTop = el.scrollHeight;
}

function detectLevel(msg) {
    if (msg.startsWith('✓') || msg.startsWith('✅')) return 'ok';
    if (msg.startsWith('✗') || msg.startsWith('❌') || msg.startsWith('💥')) return 'error';
    if (msg.startsWith('⚠') || msg.startsWith('⏹') || msg.startsWith('⛔')) return 'warn';
    return 'info';
}

/**
 * Утилита: обновить прогресс-бар.
 */
function updateProgressBar(barId, percent) {
    const bar = document.getElementById(barId);
    if (bar) bar.style.width = Math.max(0, Math.min(100, percent)) + '%';
}
