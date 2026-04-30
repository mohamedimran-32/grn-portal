# Import Celery when it is available so Django can still boot in
# lightweight local environments where the worker stack is absent.
try:
    from .celery import app as celery_app
except Exception:  # pragma: no cover - optional dependency during local dev
    celery_app = None

__all__ = ('celery_app',)
