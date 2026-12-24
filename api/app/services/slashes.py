"""Addresses answer the same with and without a slash at the end.

FastAPI would answer one spelling with a redirect. Behind the HTTPS proxy that
redirect points at http://, many clients drop the key or the body when they
follow it, and Claude Code reads any redirect as a failure. So the slash is
taken off before routing, and no redirect is ever sent.
"""

from __future__ import annotations


class TrailingSlashMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path") or ""
            if len(path) > 1 and path.endswith("/"):
                scope = dict(scope)
                scope["path"] = path.rstrip("/") or "/"
                raw = scope.get("raw_path")
                if raw:
                    scope["raw_path"] = raw.rstrip(b"/") or b"/"
        await self.app(scope, receive, send)
