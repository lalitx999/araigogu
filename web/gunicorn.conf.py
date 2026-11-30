"""gunicorn settings for production (docker-compose.prod.yml).

Chat requests wait on the AI for up to ~25s. With the old sync workers each of those held a whole
process, so 3 people chatting at once froze every other page. gthread workers serve other requests
on spare threads while some threads wait on the AI.
"""
import os

bind = "0.0.0.0:8000"
worker_class = "gthread"
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))
threads = int(os.environ.get("GUNICORN_THREADS", "8"))  # workers * threads = max requests in flight
# Must exceed web's AI_TIMEOUT_CHAT (30s): a worker busy longer than this is killed and restarted.
timeout = 60
graceful_timeout = 30
keepalive = 5
max_requests = 1000  # recycle workers now and then, in case anything leaks
max_requests_jitter = 100
accesslog = None  # web logs one line per request itself, with the request id (config/observability.py)
