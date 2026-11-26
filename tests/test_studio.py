import io
import threading
from datetime import datetime, timedelta, timezone

import pytest
import requests
from PIL import Image

from src.studio import auth, media, scheduler
from src.studio.crypto import Vault
from src.studio.db import Database, to_iso, utcnow
from src.studio.insights import placeholders_left, suggest_metadata
from src.studio.service import Studio, StudioError, display_status
from src.studio.storage import LocalStorage, R2Storage, StorageError
from src.studio.youtube_oauth import OAuthConfig, OAuthError, build_auth_url, exchange_code, refresh_access_token
from src.studio.youtube_publisher import (AuthProblem, DemoPublisher, PermissionProblem, QuotaProblem, ValidationProblem,
                                          VideoMeta, YouTubePublisher, split_tags, validate_metadata)

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 600
CFG = OAuthConfig("cid", "csecret", "http://localhost:8501/Publishing_Studio")


class Resp:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code, self._data, self.headers = status, data, headers or {}

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeHTTP:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)


def jpeg(w=40, h=30, exif=False):
    img = Image.new("RGB", (w, h), (200, 30, 90))
    out = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "SecretCamera"
        img.save(out, "JPEG", exif=ex)
    else:
        img.save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def studio(tmp_path):
    return Studio(db=Database(tmp_path / "s.db"), storage=LocalStorage(tmp_path / "media"), vault=Vault(tmp_path), oauth=CFG)


@pytest.fixture
def user(studio):
    return studio.register("fatima@example.com", "Fatima", "Sunrise2026")


def make_video(studio, uid, pid=None):
    return studio.add_video(uid, pid, "Ring_Video.mp4", io.BytesIO(MP4), len(MP4))


# ------------------------------------------------------------------ accounts
def test_register_login_and_password_rules(studio):
    u = studio.register("A@Example.com", "Ayesha", "abcdef12")
    assert u["email"] == "a@example.com"
    assert studio.login("a@example.com", "abcdef12")["id"] == u["id"]
    with pytest.raises(auth.AuthError, match="already exists"):
        studio.register("a@example.com", "X", "abcdef12")
    for bad, msg in (("short1", "8 characters"), ("onlyletters", "number"), ("12345678", "letters")):
        with pytest.raises(auth.AuthError, match=msg):
            studio.register("b@example.com", "B", bad)
    with pytest.raises(auth.AuthError, match="valid email"):
        studio.register("not-an-email", "B", "abcdef12")


def test_login_failures_do_not_reveal_whether_the_email_exists_and_lock_out(studio, user):
    with pytest.raises(auth.AuthError) as a:
        studio.login("fatima@example.com", "wrong-password1")
    with pytest.raises(auth.AuthError) as b:
        studio.login("nobody@example.com", "wrong-password1")
    assert str(a.value) == str(b.value) == auth.GENERIC_FAIL
    for _ in range(auth.MAX_FAILURES):
        with pytest.raises(auth.AuthError):
            studio.login("fatima@example.com", "wrong-password1")
    with pytest.raises(auth.AuthError, match="Too many attempts"):
        studio.login("fatima@example.com", "Sunrise2026")      # even the right password is refused while locked


def test_password_is_stored_hashed(studio, user):
    row = studio.db.one("SELECT pw_hash FROM users WHERE id=?", (user["id"],))
    assert row["pw_hash"].startswith("scrypt$") and "Sunrise2026" not in row["pw_hash"]


# ------------------------------------------------------------------- crypto
def test_vault_roundtrip_and_state_signing(tmp_path):
    v = Vault(tmp_path)
    token = v.encrypt("refresh-token-123")
    assert "refresh-token-123" not in token and v.decrypt(token) == "refresh-token-123"
    s = v.sign_state(7, now=1000)
    assert v.verify_state(s, 7, now=1100)
    assert not v.verify_state(s, 8, now=1100)             # another user
    assert not v.verify_state(s, 7, now=1000 + 16 * 60)   # expired
    assert not v.verify_state(s[:-2] + "00", 7, now=1100)  # tampered
    assert not v.verify_state("garbage", 7)
    assert Vault(tmp_path).decrypt(token) == "refresh-token-123"   # key persists on disk
    with pytest.raises(ValueError):
        Vault(tmp_path / "other").decrypt(token)


# ------------------------------------------------------------------ storage
def test_local_storage_blocks_path_traversal(tmp_path):
    st = LocalStorage(tmp_path / "m")
    st.put("users/1/a.txt", b"hi")
    assert st.get_bytes("users/1/a.txt") == b"hi"
    with st.open_path("users/1/a.txt") as p:
        assert p.read_bytes() == b"hi"
    with pytest.raises(StorageError):
        st.put("../escape.txt", b"x")
    st.delete("users/1/a.txt")
    with pytest.raises(StorageError):
        st.get_bytes("users/1/a.txt")


def test_r2_storage_uses_the_s3_calls_with_the_bucket():
    class Client:
        def __init__(self):
            self.calls = []

        def upload_fileobj(self, body, bucket, key, ExtraArgs=None):
            self.calls.append(("put", bucket, key, ExtraArgs["ContentType"], body.read()))

        def get_object(self, Bucket, Key):
            return {"Body": io.BytesIO(b"data")}

        def download_file(self, bucket, key, path):
            open(path, "wb").write(b"file")

        def delete_object(self, Bucket, Key):
            self.calls.append(("del", Bucket, Key))

        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://signed/{Params['Key']}?exp={ExpiresIn}"

    c = Client()
    r2 = R2Storage("acct", "k", "s", "my-bucket", client=c)
    r2.put("users/1/v.mp4", b"abc", "video/mp4")
    assert c.calls[0] == ("put", "my-bucket", "users/1/v.mp4", "video/mp4", b"abc")
    assert r2.get_bytes("k") == b"data"
    with r2.open_path("k") as p:
        assert p.read_bytes() == b"file"
    assert not p.exists()                                  # temp copy removed
    assert r2.preview("users/1/v.mp4").startswith("https://signed/")
    r2.delete("k")
    assert c.calls[-1] == ("del", "my-bucket", "k")


# -------------------------------------------------------------------- media
def test_images_are_validated_and_stripped_of_metadata():
    raw = jpeg(exif=True)
    assert b"SecretCamera" in raw
    clean, ext, ctype, w, h = media.clean_image(raw, "ring.jpg")
    assert (ext, ctype, w, h) == ("jpg", "image/jpeg", 40, 30) and b"SecretCamera" not in clean
    with pytest.raises(media.MediaError):
        media.clean_image(b"not an image", "x.jpg")
    with pytest.raises(media.MediaError):
        media.clean_image(b"GIF89a" + b"\x00" * 50, "x.gif")
    assert media.make_thumbnail(jpeg(300, 300)).startswith(b"\xff\xd8")
    assert Image.open(io.BytesIO(media.make_thumbnail(jpeg(300, 300)))).size == (1280, 720)


def test_video_type_is_read_from_content_not_name():
    assert media.check_video(MP4[:16], len(MP4)) == "video/mp4"
    assert media.check_video(b"\x1a\x45\xdf\xa3" + b"\x00" * 12, 100) == "video/webm"
    with pytest.raises(media.MediaError):
        media.check_video(b"MZ\x90\x00" + b"\x00" * 12, 100)     # an .exe renamed to .mp4
    with pytest.raises(media.MediaError):
        media.check_video(MP4[:16], 0)


# ------------------------------------------------------- service / ownership
def test_users_cannot_touch_each_others_data(studio, user):
    other = studio.register("other@example.com", "Other", "Passw0rd99")
    pid = studio.create_project(user["id"], "Ring launch", "Gold ring", "Hiven", "Jewelry")
    img = studio.add_image(user["id"], pid, "front.jpg", jpeg(), "Front")
    vid = make_video(studio, user["id"], pid)
    studio.connect_demo(user["id"])
    post = studio.schedule(user["id"], vid, "Gold ring", "", "", "private", datetime.now() + timedelta(days=1))
    o = other["id"]
    for call in (lambda: studio.project(o, pid), lambda: studio.images(o, pid), lambda: studio.image_bytes(o, img),
                 lambda: studio.video(o, vid), lambda: studio.post(o, post), lambda: studio.delete_post(o, post),
                 lambda: studio.delete_video(o, vid), lambda: studio.add_image(o, pid, "x.jpg", jpeg()),
                 lambda: studio.retry_now(o, post)):
        with pytest.raises(StudioError):
            call()
    assert studio.projects(o) == [] and studio.posts(o) == [] and studio.videos(o) == []


def test_project_media_flow_and_limits(studio, user):
    uid = user["id"]
    pid = studio.create_project(uid, "Ring launch", "Gold ring")
    keys = []
    for i in range(12):
        iid = studio.add_image(uid, pid, f"a{i}.jpg", jpeg(), "Side")
        keys.append(studio.db.one("SELECT key FROM images WHERE id=?", (iid,))["key"])
    with pytest.raises(StudioError, match="up to 12"):
        studio.add_image(uid, pid, "a13.jpg", jpeg())
    assert studio.projects(uid)[0]["n_images"] == 12
    other = studio.create_project(uid, "Second")
    with pytest.raises(StudioError, match="not a readable image"):
        studio.add_image(uid, other, "x.jpg", b"junk")
    studio.delete_project(uid, pid)
    assert studio.projects(uid)[0]["name"] == "Second"
    with pytest.raises(StorageError):
        studio.storage.get_bytes(keys[0])                      # files are removed with the project


def test_scheduling_rules_and_time_zone(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    when = (datetime.now() + timedelta(days=10)).replace(hour=18, minute=30, second=0, microsecond=0)  # Asia/Karachi (UTC+5)
    with pytest.raises(StudioError, match="Connect a YouTube channel"):
        studio.schedule(uid, vid, "T", "", "", "private", when)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "  Gold   ring ", "", "#gold, ring, Gold", "private", when)
    p = studio.post(uid, pid)
    assert p["scheduled_at"] == when.strftime("%Y-%m-%dT13:30:00Z") and p["title"] == "Gold ring" and p["tags"] == "gold, ring"
    assert p["is_demo"] == 1 and p["status"] == "scheduled"
    with pytest.raises(StudioError, match="future"):
        studio.schedule(uid, vid, "T", "", "", "private", datetime(2020, 1, 1, 10, 0))
    with pytest.raises(StudioError, match="title"):
        studio.schedule(uid, vid, "", "", "", "private", when)
    with pytest.raises(StudioError, match="100"):
        studio.schedule(uid, vid, "x" * 101, "", "", "private", when)
    with pytest.raises(StudioError, match="private, unlisted or public"):
        studio.schedule(uid, vid, "ok", "", "", "everyone", when)
    with pytest.raises(StudioError, match="scheduled"):
        studio.delete_video(uid, vid)


def test_edit_and_delete_rules(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "T", "", "", "private", datetime.now() + timedelta(days=2))
    studio.update_post(uid, pid, "New title", "d", "a,b", "unlisted", datetime.now() + timedelta(days=3))
    assert studio.post(uid, pid)["title"] == "New title"
    scheduler.run_once(studio, now=utcnow() + timedelta(days=4))
    assert studio.post(uid, pid)["status"] == "published"
    with pytest.raises(StudioError, match="Only scheduled or failed"):
        studio.update_post(uid, pid, "x", "", "", "private")
    studio.delete_post(uid, pid)
    assert studio.posts(uid) == []


# ---------------------------------------------------------------- scheduler
def test_demo_post_is_published_only_when_due_and_is_marked_demo(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "Gold ring", "d", "", "private", datetime.now() + timedelta(hours=3))
    assert scheduler.run_once(studio) == []                                   # not due yet
    assert display_status(studio.post(uid, pid)) == "scheduled"
    assert scheduler.run_once(studio, now=utcnow() + timedelta(hours=4)) == [(pid, "published")]
    p = studio.post(uid, pid)
    assert p["status"] == "published" and p["is_demo"] == 1 and p["youtube_video_id"].startswith("DEMO-")
    assert "nothing was uploaded" in p["note"].lower()
    assert scheduler.run_once(studio, now=utcnow() + timedelta(hours=5)) == []   # never published twice


def test_a_post_is_claimed_by_only_one_worker(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    studio.schedule(uid, vid, "Gold ring", "", "", "private", datetime.now() + timedelta(minutes=1))
    now = utcnow() + timedelta(hours=1)
    got, barrier = [], threading.Barrier(6)

    def grab():
        barrier.wait()
        got.append(scheduler.claim_next(studio, now))

    threads = [threading.Thread(target=grab) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(1 for g in got if g) == 1


class Boom:
    def __init__(self, exc):
        self.exc = exc

    def publish(self, *a, **k):
        raise self.exc


def test_retry_backoff_then_failure_and_manual_retry(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "Gold ring", "", "", "private", datetime.now() + timedelta(minutes=1))
    t0 = utcnow() + timedelta(hours=1)
    flaky = lambda s, u, prov: Boom(scheduler.TransientProblem("YouTube is temporarily unavailable (503)."))
    assert scheduler.run_once(studio, t0, flaky) == [(pid, "scheduled")]
    p = studio.post(uid, pid)
    assert p["attempts"] == 1 and p["next_attempt_at"] == to_iso(t0 + timedelta(minutes=5)) and "503" in p["error"]
    assert display_status(p, t0 + timedelta(minutes=1)) == "pending"
    assert scheduler.run_once(studio, t0 + timedelta(minutes=1), flaky) == []          # waits for its backoff
    scheduler.run_once(studio, t0 + timedelta(minutes=6), flaky)
    assert studio.post(uid, pid)["next_attempt_at"] == to_iso(t0 + timedelta(minutes=36))
    assert scheduler.run_once(studio, t0 + timedelta(hours=1), flaky) == [(pid, "failed")]
    assert display_status(studio.post(uid, pid)) == "failed"
    studio.retry_now(uid, pid, now=t0 + timedelta(hours=2))
    assert scheduler.run_once(studio, t0 + timedelta(hours=2)) == [(pid, "published")]


def test_permanent_errors_fail_immediately_and_quota_waits_hours(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    a = studio.schedule(uid, vid, "A", "", "", "private", datetime.now() + timedelta(minutes=1))
    b = studio.schedule(uid, vid, "B", "", "", "private", datetime.now() + timedelta(minutes=2))
    now = utcnow() + timedelta(hours=1)
    seq = iter([AuthProblem("Reconnect your channel."), QuotaProblem("limit reached")])
    out = scheduler.run_once(studio, now, lambda s, u, p: Boom(next(seq)))
    assert sorted(out) == sorted([(a, "failed"), (b, "scheduled")])
    assert studio.post(uid, b)["next_attempt_at"] == to_iso(now + timedelta(hours=6))


def test_unexpected_errors_never_leak_details_and_do_not_stop_the_worker(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "A", "", "", "private", datetime.now() + timedelta(minutes=1))
    scheduler.run_once(studio, utcnow() + timedelta(hours=1), lambda s, u, p: Boom(RuntimeError("token=ya29.SECRET")))
    err = studio.post(uid, pid)["error"]
    assert "SECRET" not in err and "RuntimeError" in err


def test_dead_worker_claims_are_recovered(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "A", "", "", "private", datetime.now() + timedelta(minutes=1))
    t0 = utcnow() + timedelta(hours=1)
    assert scheduler.claim_next(studio, t0)["id"] == pid
    assert scheduler.claim_next(studio, t0 + timedelta(minutes=10)) is None            # still being worked on
    again = scheduler.claim_next(studio, t0 + timedelta(hours=1))
    assert again["id"] == pid and again["attempts"] == 1


def test_missing_video_file_is_retried_then_fails(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "A", "", "", "private", datetime.now() + timedelta(minutes=1))
    studio.storage.delete(studio.video(uid, vid)["key"])
    scheduler.run_once(studio, utcnow() + timedelta(hours=1))
    assert studio.post(uid, pid)["status"] == "scheduled" and "not found" in studio.post(uid, pid)["error"]


def test_worker_thread_publishes_and_stops(studio, user):
    uid = user["id"]
    vid = make_video(studio, uid)
    studio.connect_demo(uid)
    pid = studio.schedule(uid, vid, "A", "", "", "private", datetime.now() + timedelta(seconds=0))
    w = scheduler.Worker(studio, interval=0.05).start()
    for _ in range(100):
        if studio.post(uid, pid)["status"] == "published":
            break
        threading.Event().wait(0.05)
    w.stop()
    assert studio.post(uid, pid)["status"] == "published" and not w.alive


# --------------------------------------------------------------- publisher
def pub(http, chunk=256 * 1024, token="tok"):
    return YouTubePublisher(lambda force=False: "fresh" if force else token, http=http, sleep=lambda s: None, chunk_size=chunk)


META = VideoMeta("Gold ring", "desc", ["gold"], "private")


def test_resumable_upload_sends_chunks_and_returns_the_video(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4 + b"\x01" * (600 * 1024))
    total = f.stat().st_size
    http = FakeHTTP([Resp(200, headers={"Location": "https://up/session"}),
                     Resp(308, headers={"Range": "bytes=0-262143"}), Resp(308, headers={"Range": "bytes=0-524287"}),
                     Resp(200, {"id": "abc123"}), Resp(200, {})])
    res = pub(http).publish(f, "video/mp4", META, thumbnail=b"jpg")
    assert res.video_id == "abc123" and res.url == "https://www.youtube.com/watch?v=abc123" and not res.demo
    init = http.calls[0]
    assert init[2]["headers"]["X-Upload-Content-Length"] == str(total) and init[2]["headers"]["Authorization"] == "Bearer tok"
    assert '"privacyStatus": "private"' in init[2]["data"]
    ranges = [c[2]["headers"]["Content-Range"] for c in http.calls[1:4]]
    assert ranges == [f"bytes 0-262143/{total}", f"bytes 262144-524287/{total}", f"bytes 524288-{total - 1}/{total}"]
    assert http.calls[4][1].endswith("thumbnails/set") and http.calls[4][2]["params"] == {"videoId": "abc123"}


def test_upload_resumes_after_a_server_error(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4 + b"\x01" * (300 * 1024))
    http = FakeHTTP([Resp(200, headers={"Location": "https://up/s"}), Resp(503), Resp(308),
                     Resp(308, headers={"Range": "bytes=0-262143"}), Resp(200, {"id": "zzz"})])
    assert pub(http).upload(f, "video/mp4", META)["id"] == "zzz"
    assert http.calls[2][2]["headers"]["Content-Range"].startswith("bytes */")            # asked where to resume


def test_network_error_is_survived_and_gives_up_eventually(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4)
    ok = FakeHTTP([Resp(200, headers={"Location": "u"}), requests.ConnectionError(), Resp(308), Resp(200, {"id": "q"})])
    assert pub(ok).upload(f, "video/mp4", META)["id"] == "q"
    bad = FakeHTTP([Resp(200, headers={"Location": "u"})] + [Resp(503), Resp(308)] * 8)
    with pytest.raises(scheduler.TransientProblem):
        pub(bad).upload(f, "video/mp4", META)


def test_token_is_refreshed_once_on_401(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4)
    http = FakeHTTP([Resp(401, {"error": {"errors": [{"reason": "authError"}]}}), Resp(200, headers={"Location": "u"}),
                     Resp(200, {"id": "v1"})])
    assert pub(http).upload(f, "video/mp4", META)["id"] == "v1"
    assert http.calls[1][2]["headers"]["Authorization"] == "Bearer fresh"
    again = FakeHTTP([Resp(401, {}), Resp(401, {})])
    with pytest.raises(AuthProblem):
        pub(again).upload(f, "video/mp4", META)


@pytest.mark.parametrize("status,reason,exc", [(403, "quotaExceeded", QuotaProblem), (403, "uploadLimitExceeded", QuotaProblem),
                                               (403, "forbidden", PermissionProblem), (400, "invalidTitle", ValidationProblem)])
def test_api_errors_map_to_the_right_exception(tmp_path, status, reason, exc):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4)
    http = FakeHTTP([Resp(status, {"error": {"errors": [{"reason": reason}]}})])
    with pytest.raises(exc):
        pub(http).upload(f, "video/mp4", META)


def test_thumbnail_failure_does_not_fail_the_post(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4)
    http = FakeHTTP([Resp(200, headers={"Location": "u"}), Resp(200, {"id": "v9"}), Resp(403, {})])
    res = pub(http).publish(f, "video/mp4", META, thumbnail=b"j")
    assert res.video_id == "v9" and "thumbnail" in res.note


def test_metadata_validation_and_tags():
    assert split_tags("#Gold, gold, ring\n  new  collection ") == ["Gold", "ring", "new collection"]
    with pytest.raises(ValidationProblem) as e:
        validate_metadata("x" * 101, "<b>", ["t" * 120], "secret")
    for part in ("100", "< or >", "single tag", "private, unlisted or public"):
        assert part in str(e.value)
    assert validate_metadata(" ok  title ", "d", ["a"], "public").title == "ok title"


def test_demo_publisher_is_labeled_and_needs_a_file(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(MP4)
    r = DemoPublisher().publish(f, "video/mp4", META)
    assert r.demo and r.video_id.startswith("DEMO-")
    with pytest.raises(ValidationProblem):
        DemoPublisher().publish(tmp_path / "missing.mp4", "video/mp4", META)


# -------------------------------------------------------------------- oauth
def test_auth_url_has_offline_access_state_and_scopes():
    url = build_auth_url(CFG, "STATE1")
    for part in ("response_type=code", "client_id=cid", "access_type=offline", "prompt=consent", "state=STATE1",
                 "youtube.upload"):
        assert part in url


def test_code_exchange_checks_scope_and_refresh_token():
    ok = Resp(200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"})
    t = exchange_code(CFG, "code", http=FakeHTTP([ok]))
    assert (t.access_token, t.refresh_token) == ("a", "r")
    with pytest.raises(OAuthError, match="Upload permission"):
        exchange_code(CFG, "c", http=FakeHTTP([Resp(200, {"access_token": "a", "refresh_token": "r", "scope": "email"})]))
    with pytest.raises(OAuthError, match="refresh token"):
        exchange_code(CFG, "c", http=FakeHTTP([Resp(200, {"access_token": "a", "scope": "https://www.googleapis.com/auth/youtube.upload"})]))
    with pytest.raises(OAuthError) as e:
        refresh_access_token(CFG, "r", http=FakeHTTP([Resp(400, {"error": "invalid_grant"})]))
    assert e.value.revoked
    assert refresh_access_token(CFG, "keep", http=FakeHTTP([Resp(200, {"access_token": "n", "expires_in": 100})])).refresh_token == "keep"


def google_studio(tmp_path, script):
    http = FakeHTTP(script)
    s = Studio(db=Database(tmp_path / "g.db"), storage=LocalStorage(tmp_path / "m"), vault=Vault(tmp_path), oauth=CFG, http=http)
    return s, http, s.register("g@example.com", "G", "Passw0rd99")


def test_connect_google_stores_tokens_encrypted_and_rejects_bad_state(tmp_path):
    scope = "https://www.googleapis.com/auth/youtube.upload"
    s, http, u = google_studio(tmp_path, [Resp(200, {"access_token": "ACCESS-1", "refresh_token": "REFRESH-1", "expires_in": 3600, "scope": scope}),
                                          Resp(200, {"items": [{"id": "UC1", "snippet": {"title": "Hiven Jewelry"}}]})])
    with pytest.raises(StudioError, match="expired"):
        s.complete_google_connect(u["id"], "code", "forged")
    ch = s.complete_google_connect(u["id"], "code", s.vault.sign_state(u["id"]))
    assert ch["title"] == "Hiven Jewelry" and s.account(u["id"])["channel_title"] == "Hiven Jewelry"
    raw = s.db.one("SELECT * FROM accounts WHERE user_id=?", (u["id"],))
    assert "REFRESH-1" not in raw["refresh_token_enc"] and "ACCESS-1" not in raw["access_token_enc"]
    assert s.vault.decrypt(raw["refresh_token_enc"]) == "REFRESH-1"


def test_real_publish_path_refreshes_expired_token_then_uploads(tmp_path):
    scope = "https://www.googleapis.com/auth/youtube.upload"
    s, http, u = google_studio(tmp_path, [Resp(200, {"access_token": "OLD", "refresh_token": "R", "expires_in": 3600, "scope": scope}),
                                          Resp(200, {"items": [{"id": "UC1", "snippet": {"title": "Chan"}}]})])
    s.complete_google_connect(u["id"], "c", s.vault.sign_state(u["id"]))
    with s.db.tx() as con:
        con.execute("UPDATE accounts SET expires_at=?", (to_iso(utcnow() - timedelta(minutes=5)),))
    vid = make_video(s, u["id"])
    pid = s.schedule(u["id"], vid, "Gold ring", "d", "", "private", datetime.now() + timedelta(minutes=1))
    http.script += [Resp(200, {"access_token": "NEW", "expires_in": 3600}),               # token refresh
                    Resp(200, headers={"Location": "https://up/s"}), Resp(200, {"id": "REAL1"})]
    assert scheduler.run_once(s, utcnow() + timedelta(hours=1)) == [(pid, "published")]
    p = s.post(u["id"], pid)
    assert p["youtube_url"].endswith("REAL1") and p["is_demo"] == 0
    assert http.calls[-2][2]["headers"]["Authorization"] == "Bearer NEW"


def test_revoked_google_access_marks_the_account_for_reconnect(tmp_path):
    scope = "https://www.googleapis.com/auth/youtube.upload"
    s, http, u = google_studio(tmp_path, [Resp(200, {"access_token": "A", "refresh_token": "R", "expires_in": 3600, "scope": scope}),
                                          Resp(200, {"items": [{"id": "UC1", "snippet": {"title": "Chan"}}]})])
    s.complete_google_connect(u["id"], "c", s.vault.sign_state(u["id"]))
    vid = make_video(s, u["id"])
    pid = s.schedule(u["id"], vid, "Gold ring", "", "", "private", datetime.now() + timedelta(minutes=1))
    with s.db.tx() as con:
        con.execute("UPDATE accounts SET expires_at=?", (to_iso(utcnow() - timedelta(minutes=5)),))
    http.script += [Resp(400, {"error": "invalid_grant"})]
    assert scheduler.run_once(s, utcnow() + timedelta(hours=1)) == [(pid, "failed")]
    assert s.account(u["id"])["needs_reconnect"] is True
    with pytest.raises(StudioError, match="Reconnect"):
        s.schedule(u["id"], vid, "Another", "", "", "private", datetime.now() + timedelta(days=1))


# ----------------------------------------------------------------- insights
class _P1:
    def __init__(self):
        import pandas as pd
        self.aspect_rows = pd.DataFrame({"aspect": ["design_style"] * 4 + ["durability"] * 2, "sentiment": ["positive"] * 6,
                                         "aspect_sentiment": ["positive"] * 6, "aspect_score": [0.8] * 6,
                                         "comment_id": list("abcdef"), "evidence": ["nice"] * 6, "source": ["y"] * 6})


def test_suggestions_come_from_parts_1_and_3_and_leave_placeholders():
    import pandas as pd
    p3 = type("R", (), {"needs": pd.DataFrame({"topic": ["price_inquiry", "delivery", "sizing"], "share_pct": [18.0, 2.0, 5.0]})})()
    s = suggest_metadata({"product_name": "Gold ring", "brand": "Hiven", "niche": "Jewelry", "description": ""}, None, p3)
    assert s["titles"][0] == "Gold ring | Hiven"
    assert "Price: [add your price]" in s["description"] and "Sizes:" in s["description"] and "Delivery:" not in s["description"]
    assert "Part 3" in s["sources"][0] and "hiven" in s["tags"].lower()
    assert placeholders_left(s["description"])
    assert all(len(t) <= 100 for t in s["titles"])
    from src.studio import insights
    assert insights.liked_aspects(_P1()) == ["design_style"]          # durability has only 2 mentions (< 3)
    assert insights.liked_aspects(None) == []
