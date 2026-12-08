"""Vercel serverless Python entrypoint exposing the FastAPI app."""

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.main import app  # noqa: E402


class VercelPathRewriteMiddleware:
    """Restore original /api/* path when Vercel rewrites /api/(.*) -> /api/index.py?__vercel_path=$1."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            qs = scope.get("query_string", b"").decode("utf-8", errors="ignore")
            if "__vercel_path=" in qs:
                params = parse_qs(qs, keep_blank_values=True)
                vpath = params.pop("__vercel_path", [""])[0]
                if vpath:
                    scope = dict(scope)
                    restored = f"/api/{vpath.lstrip('/')}"
                    scope["path"] = restored
                    scope["raw_path"] = restored.encode("utf-8")
                    scope["query_string"] = urlencode(params, doseq=True).encode("utf-8")
        await self.asgi_app(scope, receive, send)


app.add_middleware(VercelPathRewriteMiddleware)
