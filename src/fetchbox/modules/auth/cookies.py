"""The sign-in cookies, and their renewal.

Remembered ("Remember me"): the cookies last 14 days and are sent again each time the
session is extended (at most every 5 minutes of use), so a sign-in ends 14 days after its
last use, not after it began. Not remembered: browser-session cookies (gone when the
browser closes); the server also ends it after 12 idle hours."""

from __future__ import annotations

from typing import Any

from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fetchbox.modules.auth.deps import CSRF_COOKIE, SESSION_COOKIE
from fetchbox.modules.auth.service import SESSION_TTL

RENEW = "fb_renew_session"  # request state: (token, csrf) of a remembered session extended


def set_session_cookies(
    response: Response, token: str, csrf: str, *, secure: bool, remember: bool = True
) -> None:
    max_age = int(SESSION_TTL.total_seconds()) if remember else None
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True,
                        samesite="strict", secure=secure, path="/")  # fmt: skip
    # readable by the page, so it can echo it in X-CSRF-Token
    response.set_cookie(CSRF_COOKIE, csrf, max_age=max_age, httponly=False,
                        samesite="strict", secure=secure, path="/")  # fmt: skip


class SessionCookieRenewal:
    """Sends a remembered session's cookies again when it was extended on this request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def sending(message: Message) -> None:
            if message["type"] == "http.response.start":
                state: dict[str, Any] = scope.get("state") or {}
                renew = state.get(RENEW)
                if renew:
                    token, csrf = renew
                    cookies = Response()
                    set_session_cookies(cookies, token, csrf, secure=scope.get("scheme") == "https")
                    extra = [(k, v) for k, v in cookies.raw_headers if k == b"set-cookie"]
                    message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        await self.app(scope, receive, sending)
