"""Download a selected model through the locally installed Ollama service."""
import json
import threading
from ..llm.local import request

_lock = threading.Lock()
_progress = {'running': False, 'status': 'No download started', 'completed': 0, 'total': 0, 'error': ''}


def progress():
    with _lock:
        return dict(_progress)


def start_pull(model):
    with _lock:
        if _progress['running']:
            raise ValueError('A model download is already in progress.')
        _progress.update(running=True, status='Connecting to Ollama', completed=0, total=0, error='')

    def worker():
        try:
            with request('/api/pull', {'model': model, 'stream': True}, timeout=1800) as response:
                for line in response:
                    event = json.loads(line)
                    if event.get('error'):
                        raise RuntimeError(event['error'])
                    with _lock:
                        _progress.update(status=event.get('status', ''), completed=event.get('completed', 0), total=event.get('total', 0))
        except Exception as e:
            with _lock:
                _progress.update(error=str(e), status='Download failed')
        finally:
            with _lock:
                _progress['running'] = False
    threading.Thread(target=worker, daemon=True, name='model-download').start()
