"""Upload a video to YouTube with the Data API (resumable upload), then set its thumbnail.

``YouTubePublisher`` talks to Google. ``DemoPublisher`` pretends, never touches the network, and its
results are always marked as demo so nobody mistakes them for real YouTube videos.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMB_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
CHUNK = 8 * 1024 * 1024               # must be a multiple of 256 KiB
PRIVACY = ("private", "unlisted", "public")
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "uploadLimitExceeded",
                 "userRateLimitExceeded"}
PERMISSION_REASONS = {"forbidden", "insufficientPermissions", "youtubeSignupRequired", "channelClosed",
                      "channelSuspended", "accountDelegationForbidden"}
TIMEOUT = 120


class PublishError(Exception):
    """Base class. ``retryable`` tells the scheduler whether trying again later can help."""
    retryable = False


class ValidationProblem(PublishError):
    pass


class AuthProblem(PublishError):
    retryable = False


class QuotaProblem(PublishError):
    retryable = True


class TransientProblem(PublishError):
    retryable = True


class PermissionProblem(PublishError):
    retryable = False


@dataclass
class VideoMeta:
    title: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    privacy: str = "private"
    category_id: str = "22"
    made_for_kids: bool = False


@dataclass
class PublishResult:
    video_id: str
    url: str
    demo: bool = False
    note: str = ""


def split_tags(text: str) -> list[str]:
    seen, out = set(), []
    for t in re.split(r"[,\n]", text or ""):
        t = " ".join(t.split()).lstrip("#")
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def validate_metadata(title: str, description: str, tags: list[str], privacy: str) -> VideoMeta:
    """Apply YouTube's field rules; raises ValidationProblem listing every problem."""
    problems = []
    title = " ".join(title.split())
    if not title:
        problems.append("A title is required.")
    if len(title) > 100:
        problems.append(f"Title is {len(title)} characters; YouTube allows 100.")
    if "<" in title or ">" in title or "<" in description or ">" in description:
        problems.append("Title and description cannot contain < or >.")
    if len(description.encode("utf-8")) > 5000:
        problems.append("Description is over 5,000 bytes.")
    total = sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)
    if total > 500:
        problems.append("Tags are over YouTube's 500-character total.")
    if any(len(t) > 100 for t in tags):
        problems.append("A single tag is over 100 characters.")
    if privacy not in PRIVACY:
        problems.append("Visibility must be private, unlisted or public.")
    if problems:
        raise ValidationProblem(" ".join(problems))
    return VideoMeta(title=title, description=description, tags=tags, privacy=privacy)


def _reason(resp) -> str:
    try:
        errs = resp.json().get("error", {}).get("errors") or []
        return errs[0].get("reason", "") if errs else ""
    except (ValueError, AttributeError, KeyError, IndexError):
        return ""


def raise_for_response(resp) -> None:
    """Turn a failed API response into the right PublishError."""
    code, reason = resp.status_code, _reason(resp)
    if reason in QUOTA_REASONS:
        raise QuotaProblem(f"YouTube limit reached ({reason}). It will be retried later.")
    if code == 401 or reason in {"authError", "invalidCredentials"}:
        raise AuthProblem("YouTube rejected the saved login. Reconnect your channel.")
    if reason in PERMISSION_REASONS or code == 403:
        raise PermissionProblem(f"YouTube refused the upload ({reason or 403}). Check the channel's permissions.")
    if code >= 500 or code == 429:
        raise TransientProblem(f"YouTube is temporarily unavailable ({code}).")
    if code == 400:
        raise ValidationProblem(f"YouTube rejected the video details ({reason or 400}).")
    raise PublishError(f"YouTube returned an unexpected response ({code}).")


class YouTubePublisher:
    """``get_token`` returns a valid access token; call it with ``force=True`` after a 401."""

    def __init__(self, get_token: Callable[[bool], str], http=None, sleep: Callable[[float], None] = time.sleep,
                 chunk_size: int = CHUNK, max_retries: int = 5):
        assert chunk_size % (256 * 1024) == 0, "chunk size must be a multiple of 256 KiB"
        self.get_token, self.http, self.sleep = get_token, http or requests.Session(), sleep
        self.chunk_size, self.max_retries = chunk_size, max_retries

    def _headers(self, token: str, extra: dict | None = None) -> dict:
        return {"Authorization": f"Bearer {token}", **(extra or {})}

    def _start(self, meta: VideoMeta, size: int, content_type: str, force: bool = False) -> str:
        token = self.get_token(force)
        body = {"snippet": {"title": meta.title, "description": meta.description, "tags": meta.tags,
                            "categoryId": meta.category_id},
                "status": {"privacyStatus": meta.privacy, "selfDeclaredMadeForKids": meta.made_for_kids,
                           "embeddable": True}}
        resp = self.http.request(
            "POST", UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
            headers=self._headers(token, {"Content-Type": "application/json; charset=UTF-8",
                                          "X-Upload-Content-Length": str(size),
                                          "X-Upload-Content-Type": content_type}),
            data=json.dumps(body), timeout=TIMEOUT)
        if resp.status_code == 401 and not force:
            return self._start(meta, size, content_type, force=True)   # refresh the token once
        if resp.status_code != 200 or not resp.headers.get("Location"):
            raise_for_response(resp)
            raise PublishError("YouTube did not start the upload.")
        return resp.headers["Location"]

    def _offset(self, session_url: str, total: int) -> tuple[int, dict | None]:
        """Ask YouTube how many bytes it has. Returns (offset, finished_json_or_None)."""
        resp = self.http.request("PUT", session_url, headers={"Content-Length": "0",
                                 "Content-Range": f"bytes */{total}"}, timeout=TIMEOUT)
        if resp.status_code in (200, 201):
            return total, resp.json()
        if resp.status_code == 308:
            rng = resp.headers.get("Range")
            return (int(rng.split("-")[1]) + 1 if rng else 0), None
        raise_for_response(resp)
        raise PublishError("Could not resume the upload.")

    def upload(self, path: Path, content_type: str, meta: VideoMeta) -> dict:
        total = Path(path).stat().st_size
        session_url = self._start(meta, total, content_type)
        offset, failures = 0, 0
        with open(path, "rb") as fh:
            while True:
                fh.seek(offset)
                chunk = fh.read(self.chunk_size)
                end = offset + len(chunk) - 1
                try:
                    resp = self.http.request(
                        "PUT", session_url, data=chunk, timeout=TIMEOUT,
                        headers={"Content-Length": str(len(chunk)), "Content-Type": content_type,
                                 "Content-Range": f"bytes {offset}-{end}/{total}"})
                except requests.RequestException as exc:
                    resp = None
                    err = exc
                if resp is not None and resp.status_code in (200, 201):
                    return resp.json()
                if resp is not None and resp.status_code == 308:
                    rng = resp.headers.get("Range")
                    offset = int(rng.split("-")[1]) + 1 if rng else 0
                    failures = 0
                    continue
                if resp is not None and resp.status_code < 500 and resp.status_code != 429:
                    raise_for_response(resp)
                failures += 1
                if failures > self.max_retries:
                    raise TransientProblem("The upload kept failing; it will be retried later.")
                self.sleep(min(2 ** failures, 60))
                try:
                    offset, done = self._offset(session_url, total)
                    if done:
                        return done
                except (requests.RequestException, TransientProblem):
                    continue

    def set_thumbnail(self, video_id: str, jpeg: bytes) -> str:
        """Returns '' on success or a short note. Never raises: a missing thumbnail must not fail a post."""
        try:
            resp = self.http.request("POST", THUMB_URL, params={"videoId": video_id},
                                     headers=self._headers(self.get_token(False), {"Content-Type": "image/jpeg"}),
                                     data=jpeg, timeout=TIMEOUT)
        except (requests.RequestException, PublishError):
            return "Video published, but the thumbnail could not be set."
        if resp.status_code == 200:
            return ""
        return ("Video published, but YouTube refused the custom thumbnail "
                "(the channel may need phone verification).")

    def publish(self, path: Path, content_type: str, meta: VideoMeta, thumbnail: bytes | None = None) -> PublishResult:
        data = self.upload(path, content_type, meta)
        vid = data.get("id")
        if not vid:
            raise PublishError("YouTube finished the upload but returned no video id.")
        note = self.set_thumbnail(vid, thumbnail) if thumbnail else ""
        return PublishResult(vid, f"https://www.youtube.com/watch?v={vid}", False, note)


class DemoPublisher:
    """Pretend publisher for demos and tests: validates, 'uploads' nothing, returns a clearly fake link."""

    def publish(self, path: Path, content_type: str, meta: VideoMeta, thumbnail: bytes | None = None) -> PublishResult:
        if not Path(path).is_file():
            raise ValidationProblem("The video file is missing.")
        vid = "DEMO-" + uuid.uuid4().hex[:8]
        return PublishResult(vid, f"https://www.youtube.com/watch?v={vid}", True,
                             "Demo mode: nothing was uploaded to YouTube.")
