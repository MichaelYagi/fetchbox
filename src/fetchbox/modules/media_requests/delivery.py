"""A person's notifications outside Fetchbox: an email (through the mail server set up for
email notifications), and a push to their ntfy topic (the ntfy app on their phone shows
it). In the background: a slow mail server never holds anything up."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
import structlog

from fetchbox.core import wording
from fetchbox.modules.auth.models import AppUser

log = structlog.get_logger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
SUBJECTS = {
    "approved": "Approved", "declined": "Declined", "available": "Ready to watch",
    "leaving": "Leaving soon", "removed": "Removed", "have_it": "Already there",
    "kept": "Kept", "new_request": "New request", "keep_asked": "Asked to keep",
}  # fmt: skip


def _header(text: str) -> str:
    """A header value: as is when it's plain Latin-1, else encoded as RFC 2047 (ntfy reads
    "=?UTF-8?B?…?=", so a Japanese title isn't lost)."""
    try:
        text.encode("latin-1")
        return text
    except UnicodeEncodeError:
        return f"=?UTF-8?B?{base64.b64encode(text.encode()).decode()}?="


class Delivery:
    def __init__(self, notifications: Any, config: Any) -> None:
        self.notifications = notifications
        self.config = config
        self.transport: httpx.AsyncBaseTransport | None = None  # (tests)
        self._bg: set[asyncio.Task[None]] = set()

    def send(self, user: AppUser, kind: str, text: str) -> None:
        if not ((user.notify_email and user.email) or user.ntfy_url):
            return
        task = asyncio.create_task(self._send(user, kind, text))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _send(self, user: AppUser, kind: str, text: str) -> None:
        # in their language (English as written)
        lang = user.language
        title = f"Fetchbox: {wording.subject(kind, lang, SUBJECTS.get(kind, 'News'))}"
        text = wording.notice(text, lang)
        link = self._link(user)
        if user.notify_email and user.email:
            try:
                await self.email(user.email, title, text + (f"\n\n{link}" if link else ""))
            except Exception as exc:
                log.warning("requests.email_failed", user=user.username, error=str(exc))
        if user.ntfy_url:
            try:
                await self.push(user.ntfy_url, title, text, link)
            except Exception as exc:
                log.warning("requests.push_failed", user=user.username, error=str(exc))

    def _link(self, user: AppUser) -> str | None:
        base = self.config.current.network.public_url
        if not base:
            return None
        return f"{base}/requests"  # (My requests, or the Requests tab for an admin)

    async def email(self, to: str, subject: str, body: str) -> None:
        mailer = await self.notifications.mailer()
        if mailer is None:
            raise RuntimeError("email isn't set up (Settings > Connections > Notifications)")
        await mailer.send_to(to, subject, body, sender_name="Fetchbox")

    async def push(self, url: str, title: str, text: str, link: str | None) -> None:
        headers = {"Title": _header(title), "Tags": "clapper"}
        if link:
            headers["Click"] = link
        async with httpx.AsyncClient(timeout=TIMEOUT, transport=self.transport) as http:
            r = await http.post(url, content=text.encode(), headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"ntfy said HTTP {r.status_code}")

    async def stop(self) -> None:
        for t in list(self._bg):
            t.cancel()
