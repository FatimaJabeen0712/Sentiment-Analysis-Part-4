"""Everything the pages need, in one place. Every function takes the signed-in ``user_id`` and only
ever touches that user's rows, so one account can never read or change another's data."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from config import STUDIO_DIR

from . import auth, media
from .crypto import Vault
from .db import Database, from_iso, to_iso, utcnow
from .storage import LocalStorage, StorageError, get_storage
from .youtube_oauth import OAuthConfig, OAuthError, TokenSet, exchange_code, fetch_channel, revoke
from .youtube_publisher import split_tags, validate_metadata, ValidationProblem

MAX_IMAGES_PER_PROJECT = 12
SCHEDULE_GRACE_SECONDS = 60
EDITABLE = ("scheduled", "failed")


class StudioError(Exception):
    """A problem the user can fix; the message is safe to show."""


class Studio:
    def __init__(self, db: Database | None = None, storage=None, vault: Vault | None = None, http=None,
                 oauth: OAuthConfig | None = None):
        self.db = db or Database(STUDIO_DIR / "studio.db")
        self.storage = storage or get_storage()
        self.vault = vault or Vault(self.db.path.parent)
        self.http = http
        self.oauth = oauth if oauth is not None else OAuthConfig.from_secrets()

    # ------------------------------------------------------------------ users
    def register(self, email, name, password, tz="Asia/Karachi") -> dict:
        auth.register(self.db, email, name, password, tz)
        return auth.login(self.db, email, password)

    def login(self, email, password) -> dict:
        return auth.login(self.db, email, password)

    def user(self, user_id: int) -> dict:
        r = self.db.one("SELECT id,email,name,tz FROM users WHERE id=?", (user_id,))
        if not r:
            raise StudioError("Account not found.")
        return dict(r)

    # --------------------------------------------------------------- projects
    def create_project(self, uid, name, product_name="", brand="", niche="Both", description="") -> int:
        name = " ".join(name.split())
        if not name:
            raise StudioError("Give the project a name.")
        with self.db.tx() as con:
            return int(con.execute(
                "INSERT INTO projects(user_id,name,product_name,brand,niche,description,created_at) VALUES (?,?,?,?,?,?,?)",
                (uid, name[:120], product_name.strip()[:120], brand.strip()[:80], niche, description.strip()[:2000],
                 to_iso(utcnow()))).lastrowid)

    def projects(self, uid) -> list[dict]:
        rows = self.db.all("""SELECT p.*, (SELECT COUNT(*) FROM images i WHERE i.project_id=p.id) n_images,
                              (SELECT COUNT(*) FROM videos v WHERE v.project_id=p.id) n_videos
                              FROM projects p WHERE p.user_id=? ORDER BY p.id DESC""", (uid,))
        return [dict(r) for r in rows]

    def project(self, uid, pid) -> dict:
        r = self.db.one("SELECT * FROM projects WHERE id=? AND user_id=?", (pid, uid))
        if not r:
            raise StudioError("Project not found.")
        return dict(r)

    def update_project(self, uid, pid, **fields) -> None:
        self.project(uid, pid)
        allowed = {k: v for k, v in fields.items() if k in ("name", "product_name", "brand", "niche", "description")}
        if not allowed:
            return
        with self.db.tx() as con:
            con.execute("UPDATE projects SET " + ",".join(f"{k}=?" for k in allowed) + " WHERE id=? AND user_id=?",
                        (*allowed.values(), pid, uid))

    def delete_project(self, uid, pid) -> None:
        self.project(uid, pid)
        busy = self.db.one("""SELECT COUNT(*) c FROM posts p JOIN videos v ON v.id=p.video_id
                              WHERE v.project_id=? AND p.user_id=? AND p.status IN ('scheduled','publishing')""",
                           (pid, uid))["c"]
        if busy:
            raise StudioError("This project has scheduled videos. Delete or publish those first.")
        for r in self.db.all("SELECT key FROM images WHERE project_id=? AND user_id=?", (pid, uid)):
            self._remove_file(r["key"])
        with self.db.tx() as con:
            con.execute("DELETE FROM images WHERE project_id=? AND user_id=?", (pid, uid))
            con.execute("UPDATE videos SET project_id=NULL WHERE project_id=? AND user_id=?", (pid, uid))
            con.execute("DELETE FROM projects WHERE id=? AND user_id=?", (pid, uid))

    # ----------------------------------------------------------------- images
    def add_image(self, uid, pid, filename: str, data: bytes, angle: str = "Front") -> int:
        self.project(uid, pid)
        n = self.db.one("SELECT COUNT(*) c FROM images WHERE project_id=?", (pid,))["c"]
        if n >= MAX_IMAGES_PER_PROJECT:
            raise StudioError(f"A project can hold up to {MAX_IMAGES_PER_PROJECT} images.")
        try:
            clean, ext, ctype, w, h = media.clean_image(data, filename)
        except media.MediaError as exc:
            raise StudioError(f"{filename or 'Image'}: {exc}") from exc
        key = f"users/{uid}/images/{uuid.uuid4().hex}.{ext}"
        self.storage.put(key, clean, ctype)
        with self.db.tx() as con:
            return int(con.execute(
                "INSERT INTO images(project_id,user_id,key,filename,angle,width,height,size,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, uid, key, Path(filename).name[:120] or "image", angle if angle in media.ANGLES else "Other",
                 w, h, len(clean), to_iso(utcnow()))).lastrowid)

    def images(self, uid, pid) -> list[dict]:
        self.project(uid, pid)
        return [dict(r) for r in self.db.all("SELECT * FROM images WHERE project_id=? AND user_id=? ORDER BY id", (pid, uid))]

    def image_bytes(self, uid, image_id) -> bytes:
        r = self.db.one("SELECT key FROM images WHERE id=? AND user_id=?", (image_id, uid))
        if not r:
            raise StudioError("Image not found.")
        return self.storage.get_bytes(r["key"])

    def delete_image(self, uid, image_id) -> None:
        r = self.db.one("SELECT key FROM images WHERE id=? AND user_id=?", (image_id, uid))
        if not r:
            raise StudioError("Image not found.")
        self._remove_file(r["key"])
        with self.db.tx() as con:
            con.execute("DELETE FROM images WHERE id=? AND user_id=?", (image_id, uid))

    # ----------------------------------------------------------------- videos
    def add_video(self, uid, pid: int | None, filename: str, fh: BinaryIO, size: int, title="", description="", tags="") -> int:
        if pid is not None:
            self.project(uid, pid)
        head = fh.read(16)
        try:
            ctype = media.check_video(head, size)
        except media.MediaError as exc:
            raise StudioError(f"{filename or 'Video'}: {exc}") from exc
        fh.seek(0)
        ext = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm", "video/x-msvideo": "avi"}[ctype]
        key = f"users/{uid}/videos/{uuid.uuid4().hex}.{ext}"
        self.storage.put(key, fh, ctype)
        stem = Path(filename).stem.replace("_", " ").replace("-", " ").strip()
        with self.db.tx() as con:
            return int(con.execute(
                "INSERT INTO videos(project_id,user_id,key,filename,content_type,size,title,description,tags,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (pid, uid, key, Path(filename).name[:120] or "video", ctype, size, (title or stem)[:100], description, tags,
                 to_iso(utcnow()))).lastrowid)

    def videos(self, uid, pid: int | None = None) -> list[dict]:
        sql = """SELECT v.*, p.name project_name,
                 (SELECT COUNT(*) FROM posts x WHERE x.video_id=v.id) n_posts
                 FROM videos v LEFT JOIN projects p ON p.id=v.project_id WHERE v.user_id=?"""
        args: tuple = (uid,)
        if pid is not None:
            sql += " AND v.project_id=?"
            args += (pid,)
        return [dict(r) for r in self.db.all(sql + " ORDER BY v.id DESC", args)]

    def video(self, uid, vid) -> dict:
        r = self.db.one("SELECT * FROM videos WHERE id=? AND user_id=?", (vid, uid))
        if not r:
            raise StudioError("Video not found.")
        return dict(r)

    def video_preview(self, uid, vid) -> str | None:
        return self.storage.preview(self.video(uid, vid)["key"])

    def update_video(self, uid, vid, title: str, description: str, tags: str) -> None:
        self.video(uid, vid)
        with self.db.tx() as con:
            con.execute("UPDATE videos SET title=?,description=?,tags=? WHERE id=? AND user_id=?",
                        (title.strip()[:100], description, tags, vid, uid))

    def delete_video(self, uid, vid) -> None:
        v = self.video(uid, vid)
        if self.db.one("SELECT COUNT(*) c FROM posts WHERE video_id=? AND status IN ('scheduled','publishing')", (vid,))["c"]:
            raise StudioError("This video is scheduled. Delete the scheduled post first.")
        self._remove_file(v["key"])
        with self.db.tx() as con:
            con.execute("DELETE FROM videos WHERE id=? AND user_id=?", (vid, uid))

    def _remove_file(self, key: str) -> None:
        try:
            self.storage.delete(key)
        except StorageError:
            pass  # the database row is removed anyway; an orphaned file is harmless

    # ---------------------------------------------------------------- channel
    def account(self, uid) -> dict | None:
        r = self.db.one("SELECT user_id,provider,channel_id,channel_title,connected_at,refresh_token_enc FROM accounts WHERE user_id=?", (uid,))
        if not r:
            return None
        d = dict(r)
        d["needs_reconnect"] = d["provider"] == "google" and not d.pop("refresh_token_enc")
        d.pop("refresh_token_enc", None)
        return d

    def connect_demo(self, uid) -> None:
        with self.db.tx() as con:
            con.execute("""INSERT OR REPLACE INTO accounts(user_id,provider,channel_id,channel_title,connected_at)
                           VALUES (?,?,?,?,?)""", (uid, "demo", "DEMO", "Demo channel (nothing is uploaded)", to_iso(utcnow())))

    def auth_url(self, uid) -> str:
        from .youtube_oauth import build_auth_url
        if not self.oauth:
            raise StudioError("Google sign-in is not configured yet. See the setup steps on this page.")
        return build_auth_url(self.oauth, self.vault.sign_state(uid))

    def complete_google_connect(self, uid, code: str, state: str) -> dict:
        if not self.oauth:
            raise StudioError("Google sign-in is not configured.")
        if not self.vault.verify_state(state or "", uid):
            raise StudioError("This sign-in link expired or belongs to another account. Start again.")
        try:
            kw = {"http": self.http} if self.http else {}
            tokens = exchange_code(self.oauth, code, **kw)
            channel = fetch_channel(tokens.access_token, **kw)
        except OAuthError as exc:
            raise StudioError(str(exc)) from exc
        self.save_tokens(uid, tokens, channel)
        return channel

    def save_tokens(self, uid, tokens: TokenSet, channel: dict | None = None) -> None:
        enc_r = self.vault.encrypt(tokens.refresh_token) if tokens.refresh_token else None
        with self.db.tx() as con:
            if channel is not None:
                con.execute("""INSERT OR REPLACE INTO accounts(user_id,provider,channel_id,channel_title,refresh_token_enc,
                               access_token_enc,expires_at,scope,connected_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                            (uid, "google", channel["id"], channel["title"], enc_r, self.vault.encrypt(tokens.access_token),
                             tokens.expires_at, tokens.scope, to_iso(utcnow())))
            else:
                con.execute("UPDATE accounts SET access_token_enc=?, expires_at=?, refresh_token_enc=COALESCE(?,refresh_token_enc) WHERE user_id=?",
                            (self.vault.encrypt(tokens.access_token), tokens.expires_at, enc_r, uid))

    def disconnect(self, uid) -> None:
        r = self.db.one("SELECT provider, refresh_token_enc FROM accounts WHERE user_id=?", (uid,))
        if r and r["provider"] == "google" and r["refresh_token_enc"]:
            try:
                revoke(self.vault.decrypt(r["refresh_token_enc"]), **({"http": self.http} if self.http else {}))
            except ValueError:
                pass
        with self.db.tx() as con:
            con.execute("DELETE FROM accounts WHERE user_id=?", (uid,))

    # ------------------------------------------------------------------ posts
    def to_utc(self, uid, local: datetime) -> datetime:
        """A time typed in the user's own time zone -> UTC."""
        zone = auth.zone(self.user(uid)["tz"])
        return (local.replace(tzinfo=zone) if local.tzinfo is None else local)

    def schedule(self, uid, video_id, title, description, tags_text, privacy, when: datetime,
                 made_for_kids=False, use_thumbnail=True, category_id="22", now: datetime | None = None) -> int:
        now = now or utcnow()
        v = self.video(uid, video_id)
        acct = self.account(uid)
        if not acct:
            raise StudioError("Connect a YouTube channel first (Channel tab). The demo channel works without Google.")
        if acct["needs_reconnect"]:
            raise StudioError("Your YouTube login expired. Reconnect your channel first.")
        try:
            validate_metadata(title, description, split_tags(tags_text), privacy)
        except ValidationProblem as exc:
            raise StudioError(str(exc)) from exc
        when_utc = self.to_utc(uid, when)
        if when_utc < now - timedelta(seconds=SCHEDULE_GRACE_SECONDS):
            raise StudioError("Pick a time in the future.")
        if when_utc > now + timedelta(days=365):
            raise StudioError("Pick a time within the next year.")
        iso = to_iso(max(when_utc, now))
        with self.db.tx() as con:
            return int(con.execute(
                """INSERT INTO posts(user_id,video_id,title,description,tags,privacy,made_for_kids,category_id,use_thumbnail,
                   scheduled_at,status,next_attempt_at,is_demo,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'scheduled',?,?,?,?)""",
                (uid, v["id"], " ".join(title.split()), description, ", ".join(split_tags(tags_text)), privacy, int(made_for_kids),
                 category_id, int(use_thumbnail), iso, iso, int(acct["provider"] == "demo"), to_iso(now), to_iso(now))).lastrowid)

    def post(self, uid, pid) -> dict:
        r = self.db.one("""SELECT p.*, v.filename video_filename, v.project_id FROM posts p JOIN videos v ON v.id=p.video_id
                           WHERE p.id=? AND p.user_id=?""", (pid, uid))
        if not r:
            raise StudioError("Scheduled post not found.")
        return dict(r)

    def posts(self, uid) -> list[dict]:
        rows = self.db.all("""SELECT p.*, v.filename video_filename, v.project_id FROM posts p JOIN videos v ON v.id=p.video_id
                              WHERE p.user_id=? ORDER BY p.scheduled_at DESC, p.id DESC""", (uid,))
        return [dict(r) for r in rows]

    def update_post(self, uid, pid, title, description, tags_text, privacy, when: datetime | None = None,
                    now: datetime | None = None) -> None:
        now = now or utcnow()
        p = self.post(uid, pid)
        if p["status"] not in EDITABLE:
            raise StudioError("Only scheduled or failed posts can be edited.")
        try:
            validate_metadata(title, description, split_tags(tags_text), privacy)
        except ValidationProblem as exc:
            raise StudioError(str(exc)) from exc
        sched, nxt = p["scheduled_at"], p["next_attempt_at"]
        if when is not None:
            when_utc = self.to_utc(uid, when)
            if when_utc < now - timedelta(seconds=SCHEDULE_GRACE_SECONDS):
                raise StudioError("Pick a time in the future.")
            sched = nxt = to_iso(max(when_utc, now))
        with self.db.tx() as con:
            cur = con.execute("""UPDATE posts SET title=?,description=?,tags=?,privacy=?,scheduled_at=?,next_attempt_at=?,
                                 status='scheduled',error='',attempts=CASE WHEN status='failed' THEN 0 ELSE attempts END,
                                 updated_at=? WHERE id=? AND user_id=? AND status IN ('scheduled','failed')""",
                              (" ".join(title.split()), description, ", ".join(split_tags(tags_text)), privacy, sched, nxt,
                               to_iso(now), pid, uid))
            if cur.rowcount == 0:
                raise StudioError("This post just started publishing and can no longer be edited.")

    def delete_post(self, uid, pid) -> None:
        with self.db.tx() as con:
            cur = con.execute("DELETE FROM posts WHERE id=? AND user_id=? AND status!='publishing'", (pid, uid))
            if cur.rowcount == 0:
                raise StudioError("This post is publishing right now or does not exist.")

    def retry_now(self, uid, pid, now: datetime | None = None) -> None:
        now = to_iso(now or utcnow())
        with self.db.tx() as con:
            cur = con.execute("""UPDATE posts SET status='scheduled', attempts=0, error='', scheduled_at=?, next_attempt_at=?,
                                 updated_at=? WHERE id=? AND user_id=? AND status='failed'""", (now, now, now, pid, uid))
            if cur.rowcount == 0:
                raise StudioError("Only failed posts can be retried.")

    def counts(self, uid, now: datetime | None = None) -> dict:
        out = {"scheduled": 0, "pending": 0, "published": 0, "failed": 0}
        for p in self.posts(uid):
            out[display_status(p, now)] += 1
        return out


def display_status(post: dict, now: datetime | None = None) -> str:
    """The four states shown to users: scheduled (waiting for its time), pending (due, publishing or waiting to
    retry), published, failed."""
    s = post["status"]
    if s in ("published", "failed"):
        return s
    now_iso = to_iso(now or utcnow())
    if s == "publishing" or post["attempts"] > 0 or post["next_attempt_at"] <= now_iso:
        return "pending"
    return "scheduled"
