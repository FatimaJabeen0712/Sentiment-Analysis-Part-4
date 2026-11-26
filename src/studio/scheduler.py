"""Background publishing. A worker thread (or ``run_scheduler.py``) wakes up regularly, claims posts
whose time has come and publishes them. Claiming is one atomic database step, so two workers can never
publish the same post. Failures are retried with growing delays, then marked failed."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

import requests

from src.security import scrub_secrets

from . import media
from .db import from_iso, to_iso, utcnow
from .service import Studio
from .storage import StorageError
from .youtube_oauth import OAuthError, refresh_access_token
from .youtube_publisher import (AuthProblem, DemoPublisher, PublishError, PublishResult, QuotaProblem,
                                TransientProblem, YouTubePublisher, split_tags, validate_metadata)

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
BACKOFF_MINUTES = (5, 30)             # after attempt 1 and 2
QUOTA_BACKOFF_HOURS = 6
STALE_AFTER = timedelta(minutes=45)   # a claim older than this means the worker died
PER_RUN_LIMIT = 10


class TokenManager:
    """Hands out a valid access token for one user, refreshing it when needed."""

    def __init__(self, studio: Studio, uid: int):
        self.s, self.uid = studio, uid

    def __call__(self, force: bool = False) -> str:
        row = self.s.db.one("SELECT * FROM accounts WHERE user_id=?", (self.uid,))
        if not row or not row["refresh_token_enc"]:
            raise AuthProblem("YouTube is not connected. Reconnect your channel.")
        if not force and row["access_token_enc"] and row["expires_at"] and \
                from_iso(row["expires_at"]) > utcnow() + timedelta(seconds=90):
            return self.s.vault.decrypt(row["access_token_enc"])
        if not self.s.oauth:
            raise AuthProblem("Google sign-in is not configured on this server.")
        try:
            tokens = refresh_access_token(self.s.oauth, self.s.vault.decrypt(row["refresh_token_enc"]),
                                          **({"http": self.s.http} if self.s.http else {}))
        except OAuthError as exc:
            if exc.revoked:
                with self.s.db.tx() as con:   # forget the dead token so the UI asks to reconnect
                    con.execute("UPDATE accounts SET refresh_token_enc=NULL, access_token_enc=NULL WHERE user_id=?", (self.uid,))
                raise AuthProblem("Google access was revoked or expired. Reconnect your channel.") from exc
            raise TransientProblem("Could not refresh the YouTube login right now.") from exc
        except requests.RequestException as exc:
            raise TransientProblem("Could not reach Google to refresh the login.") from exc
        self.s.save_tokens(self.uid, tokens)
        return tokens.access_token


def default_publisher(studio: Studio, uid: int, provider: str):
    if provider == "demo":
        return DemoPublisher()
    return YouTubePublisher(TokenManager(studio, uid), http=studio.http)


def claim_next(studio: Studio, now: datetime | None = None) -> dict | None:
    now = now or utcnow()
    with studio.db.tx() as con:
        # a worker that died mid-upload leaves the post 'publishing'; put it back in line
        con.execute("""UPDATE posts SET status='scheduled', attempts=attempts+1, next_attempt_at=?, updated_at=?
                       WHERE status='publishing' AND claimed_at<?""", (to_iso(now), to_iso(now), to_iso(now - STALE_AFTER)))
        row = con.execute("""SELECT id FROM posts WHERE status='scheduled' AND next_attempt_at<=?
                             ORDER BY next_attempt_at, id LIMIT 1""", (to_iso(now),)).fetchone()
        if not row:
            return None
        con.execute("UPDATE posts SET status='publishing', claimed_at=?, updated_at=? WHERE id=?",
                    (to_iso(now), to_iso(now), row["id"]))
        return dict(con.execute("SELECT * FROM posts WHERE id=?", (row["id"],)).fetchone())


def _finish(studio: Studio, post_id: int, now: datetime, **fields) -> None:
    fields["updated_at"] = to_iso(now)
    with studio.db.tx() as con:
        con.execute("UPDATE posts SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(), post_id))


def _thumbnail(studio: Studio, post: dict, video: dict) -> bytes | None:
    if not post["use_thumbnail"] or not video.get("project_id"):
        return None
    rows = studio.db.all("SELECT id FROM images WHERE project_id=? AND user_id=? ORDER BY (angle='Front') DESC, id LIMIT 1",
                         (video["project_id"], post["user_id"]))
    if not rows:
        return None
    try:
        return media.make_thumbnail(studio.image_bytes(post["user_id"], rows[0]["id"]))
    except (media.MediaError, StorageError, Exception):  # noqa: BLE001 - a thumbnail must never stop a post
        return None


def process(studio: Studio, post: dict, publisher_for: Callable = default_publisher, now: datetime | None = None) -> str:
    """Publish one claimed post. Returns the new status."""
    now = now or utcnow()
    pid, uid = post["id"], post["user_id"]
    try:
        acct = studio.db.one("SELECT provider FROM accounts WHERE user_id=?", (uid,))
        video = studio.db.one("SELECT * FROM videos WHERE id=? AND user_id=?", (post["video_id"], uid))
        if not acct:
            raise AuthProblem("No YouTube channel is connected.")
        if not video:
            raise PublishError("The video was removed.")
        meta = validate_metadata(post["title"], post["description"], split_tags(post["tags"]), post["privacy"])
        meta.made_for_kids, meta.category_id = bool(post["made_for_kids"]), post["category_id"]
        publisher = publisher_for(studio, uid, acct["provider"])
        thumb = _thumbnail(studio, post, dict(video))
        with studio.storage.open_path(video["key"]) as path:
            result: PublishResult = publisher.publish(path, video["content_type"], meta, thumb)
        _finish(studio, pid, now, status="published", youtube_video_id=result.video_id, youtube_url=result.url,
                is_demo=int(result.demo), note=result.note, error="", published_at=to_iso(now))
        return "published"
    except QuotaProblem as exc:
        return _retry_or_fail(studio, post, now, str(exc), timedelta(hours=QUOTA_BACKOFF_HOURS), True)
    except StorageError as exc:
        return _retry_or_fail(studio, post, now, str(exc), timedelta(minutes=BACKOFF_MINUTES[0]), True)
    except PublishError as exc:
        return _retry_or_fail(studio, post, now, str(exc), timedelta(minutes=BACKOFF_MINUTES[0]), exc.retryable)
    except Exception as exc:  # noqa: BLE001 - never let one post stop the worker
        log.exception("unexpected error publishing post %s", pid)
        return _retry_or_fail(studio, post, now, f"Unexpected error ({type(exc).__name__}).", timedelta(minutes=30), True)


def _retry_or_fail(studio: Studio, post: dict, now: datetime, message: str, delay: timedelta, retryable: bool) -> str:
    attempts = post["attempts"] + 1
    message = scrub_secrets(message)[:300]
    if not retryable or attempts >= MAX_ATTEMPTS:
        _finish(studio, post["id"], now, status="failed", attempts=attempts, error=message)
        return "failed"
    if delay == timedelta(minutes=BACKOFF_MINUTES[0]) and attempts >= 2:
        delay = timedelta(minutes=BACKOFF_MINUTES[1])
    _finish(studio, post["id"], now, status="scheduled", attempts=attempts, error=message,
            next_attempt_at=to_iso(now + delay))
    return "scheduled"


def run_once(studio: Studio, now: datetime | None = None, publisher_for: Callable = default_publisher,
             limit: int = PER_RUN_LIMIT) -> list[tuple[int, str]]:
    """Publish everything that is due (up to ``limit``). Returns [(post_id, new_status), ...]."""
    out = []
    for _ in range(limit):
        post = claim_next(studio, now)
        if not post:
            break
        out.append((post["id"], process(studio, post, publisher_for, now)))
    return out


class Worker:
    """A daemon thread that calls ``run_once`` every ``interval`` seconds."""

    def __init__(self, studio: Studio, interval: float = 30.0, publisher_for: Callable = default_publisher):
        self.studio, self.interval, self.publisher_for = studio, interval, publisher_for
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.last_tick: datetime | None = None
        self.last_error = ""

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                run_once(self.studio, publisher_for=self.publisher_for)
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}"
                log.exception("scheduler tick failed")
            self.last_tick = utcnow()
            self._stop.wait(self.interval)

    def start(self) -> "Worker":
        if not (self.thread and self.thread.is_alive()):
            self._stop.clear()
            self.thread = threading.Thread(target=self._loop, name="studio-scheduler", daemon=True)
            self.thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self.thread:
            self.thread.join(timeout=5)

    @property
    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())
