"""Part 4 - Publishing Studio: product media, scheduling and automatic YouTube publishing."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import MAX_VIDEO_MB  # noqa: E402
from src.studio import auth  # noqa: E402
from src.studio.insights import placeholders_left, suggest_metadata  # noqa: E402
from src.studio.media import ANGLES  # noqa: E402
from src.studio.scheduler import Worker  # noqa: E402
from src.studio.service import Studio, StudioError, display_status  # noqa: E402
from src.studio.storage import r2_configured  # noqa: E402
from src.studio.youtube_oauth import SETUP  # noqa: E402
from src.studio.youtube_publisher import split_tags  # noqa: E402
from src.ui import apply_theme, card, chip, kpis, note, section, sidebar_nav  # noqa: E402

st.set_page_config(page_title="Publishing Studio", layout="wide")
sidebar_nav()
apply_theme("Publishing Studio", "Upload product media, pick a time, and let the studio post to YouTube for you.",
            tag="PART 4 · PUBLISH")
S = st.session_state
S.setdefault("uid", None)


@st.cache_resource(show_spinner=False)
def get_studio() -> Studio:
    return Studio()


@st.cache_resource(show_spinner=False)
def get_worker() -> Worker:
    return Worker(get_studio(), interval=30.0).start()


studio = get_studio()
worker = get_worker()
if not worker.alive:
    worker.start()

STATUS_CHIP = {"scheduled": "info", "pending": "warn", "published": "good", "failed": "bad"}


def fmt_local(iso: str | None, tz: str) -> str:
    if not iso:
        return ""
    from src.studio.db import from_iso
    return from_iso(iso).astimezone(auth.zone(tz)).strftime("%d %b %Y, %H:%M")


# ------------------------------------------------------------------ sign in / register
if S.uid is None:
    left, right = st.columns([3, 2], gap="large")
    with left:
        section("Your studio, one login", "Create an account to keep your projects, videos and schedule private to you.")
        mode = st.segmented_control("I want to", ["Sign in", "Create account"], default="Sign in", key="auth_mode") or "Sign in"
        with st.form("auth_form"):
            email = st.text_input("Email")
            name = st.text_input("Your name") if mode == "Create account" else ""
            pw = st.text_input("Password", type="password", help="At least 8 characters with letters and a number.")
            tz = st.text_input("Time zone", "Asia/Karachi") if mode == "Create account" else "Asia/Karachi"
            go = st.form_submit_button(mode, type="primary")
        if go:
            try:
                user = studio.register(email, name, pw, tz) if mode == "Create account" else studio.login(email, pw)
                S.uid = user["id"]
                st.rerun()
            except (StudioError, auth.AuthError) as exc:
                st.error(str(exc))
    with right:
        section("How it works")
        for n, t in enumerate(["Add a product and its photos from every angle.", "Upload the video; it is stored safely.",
                               "Choose the date and time.", "The studio publishes and shows you the YouTube link."], 1):
            card(f"{n}. {t}")
    st.stop()

uid = S.uid
try:
    user = studio.user(uid)
except StudioError:
    S.uid = None
    st.rerun()

# ------------------------------------------------------------------ Google redirect
qp = st.query_params
if "code" in qp and "state" in qp:
    try:
        ch = studio.complete_google_connect(uid, qp["code"], qp["state"])
        S["notice4"] = f"Connected to {ch.get('title') or 'your channel'}."
    except StudioError as exc:
        S["notice4"] = f"Could not connect: {exc}"
    st.query_params.clear()
if S.get("notice4"):
    note(S.pop("notice4"), "info")

with st.sidebar:
    st.markdown(f"**{user['name']}**")
    st.caption(user["email"])
    if st.button("Sign out", key="signout"):
        S.uid = None
        st.rerun()

acct = studio.account(uid)
counts = studio.counts(uid)
projects = studio.projects(uid)
kpis([("Scheduled", counts["scheduled"], "waiting for their time"), ("Pending", counts["pending"], "publishing or retrying"),
      ("Published", counts["published"], "live on YouTube"), ("Failed", counts["failed"], "need your attention")])
if acct is None:
    note("No channel connected yet. Open the Channel tab; the demo channel lets you try everything without Google.", "warn")
elif acct["provider"] == "demo":
    note("Demo channel: scheduling works, but nothing is uploaded and links are marked DEMO.", "warn")
elif acct["needs_reconnect"]:
    note("Your YouTube login expired. Reconnect in the Channel tab.", "warn")

tab_lib, tab_sched, tab_queue, tab_chan = st.tabs(["Library", "Schedule a post", "Queue", "Channel & storage"])

# ------------------------------------------------------------------ library
with tab_lib:
    section("Products", "A project is one product: its details, photos from several angles, and its videos.")
    with st.expander("New product", expanded=not projects):
        with st.form("new_project", clear_on_submit=True):
            c1, c2 = st.columns(2)
            pname = c1.text_input("Project name")
            product = c2.text_input("Product name")
            brand = c1.text_input("Brand")
            niche = c2.selectbox("Category", ["Both", "Jewelry", "Clothing"])
            desc = st.text_area("Product details", height=80)
            if st.form_submit_button("Create product", type="primary"):
                try:
                    studio.create_project(uid, pname or product, product, brand, niche, desc)
                    st.rerun()
                except StudioError as exc:
                    st.error(str(exc))
    if projects:
        names = {p["id"]: p["name"] for p in projects}
        pid = st.selectbox("Product", list(names), format_func=names.get, key="lib_pid")
        proj = studio.project(uid, pid)
        imgs, vids = studio.images(uid, pid), studio.videos(uid, pid)
        pic, vid = st.tabs([f"Photos ({len(imgs)})", f"Videos ({len(vids)})"])
        with pic:
            c1, c2 = st.columns([2, 1])
            files = c1.file_uploader("Add photos (JPEG, PNG or WebP)", ["jpg", "jpeg", "png", "webp"],
                                     accept_multiple_files=True, key=f"imgs_{pid}")
            angle = c2.selectbox("Angle", ANGLES)
            if files and st.button("Save photos", type="primary", key="save_imgs"):
                for f in files:
                    try:
                        studio.add_image(uid, pid, f.name, f.getvalue(), angle)
                    except StudioError as exc:
                        st.error(f"{f.name}: {exc}")
                st.rerun()
            if imgs:
                cols = st.columns(4)
                for i, im in enumerate(imgs):
                    with cols[i % 4]:
                        try:
                            st.image(studio.image_bytes(uid, im["id"]), caption=im["angle"], width="stretch")
                        except StudioError:
                            st.caption("missing file")
                        if st.button("Remove", key=f"rmimg{im['id']}"):
                            studio.delete_image(uid, im["id"])
                            st.rerun()
        with vid:
            up = st.file_uploader(f"Upload a video (MP4, MOV, WebM or AVI, up to {MAX_VIDEO_MB} MB)",
                                  ["mp4", "mov", "webm", "avi"], key=f"vid_{pid}")
            if up and st.button("Save video", type="primary", key="save_vid"):
                try:
                    studio.add_video(uid, pid, up.name, up, up.size, title=proj["product_name"] or proj["name"])
                    st.rerun()
                except StudioError as exc:
                    st.error(str(exc))
            for v in vids:
                with st.container(border=True):
                    a, b = st.columns([2, 3])
                    url = studio.video_preview(uid, v["id"])
                    if url:
                        a.video(url)
                    else:
                        a.caption("Preview is available once the video is stored in R2 or served from disk.")
                    b.markdown(f"**{v['filename']}**")
                    if b.button("Delete video", key=f"rmvid{v['id']}"):
                        try:
                            studio.delete_video(uid, v["id"])
                            st.rerun()
                        except StudioError as exc:
                            st.error(str(exc))
        with st.expander("Delete this product"):
            if st.button("Delete product and its files", key="delproj"):
                try:
                    studio.delete_project(uid, pid)
                    st.rerun()
                except StudioError as exc:
                    st.error(str(exc))

# ------------------------------------------------------------------ schedule
with tab_sched:
    vids_all = studio.videos(uid)
    if not vids_all:
        note("Upload a video in the Library first.", "info")
    else:
        section("Schedule a post", "Times are in your time zone: " + user["tz"])
        vmap = {v["id"]: v["filename"] for v in vids_all}
        vid_id = st.selectbox("Video", list(vmap), format_func=vmap.get, key="sch_vid")
        v = studio.video(uid, vid_id)
        proj = studio.project(uid, v["project_id"]) if v.get("project_id") else {}
        sug = suggest_metadata(proj, S.get("bundle"), S.get("aud_result")) if proj else None
        if sug:
            with st.expander("Suggested wording from your customer research (Parts 1 and 3)"):
                for t in sug["titles"]:
                    st.markdown(f"- {t}")
                st.caption("Sources: " + "; ".join(sug["sources"]) if sug["sources"] else
                           "Run Part 1 or Part 3 to get suggestions based on real comments.")
                if st.button("Use these suggestions", key="use_sug"):
                    S["f_title"], S["f_desc"], S["f_tags"] = sug["titles"][0], sug["description"], sug["tags"]
        title = st.text_input("Title", key="f_title")
        desc = st.text_area("Description", key="f_desc", height=140)
        tags = st.text_input("Tags (comma separated)", key="f_tags")
        left = placeholders_left(title + " " + desc)
        if left:
            note("Replace these placeholders before posting: " + ", ".join(left), "warn")
        c1, c2, c3 = st.columns(3)
        privacy = c1.selectbox("Visibility", ["private", "unlisted", "public"])
        local_now = datetime.now(auth.zone(user["tz"])) + timedelta(hours=1)
        day = c2.date_input("Date", local_now.date())
        hour = c3.time_input("Time", local_now.time().replace(second=0, microsecond=0))
        use_thumb = st.checkbox("Use my first photo as the thumbnail", True)
        if st.button("Schedule post", type="primary", key="do_sched"):
            try:
                studio.schedule(uid, vid_id, title, desc, tags, privacy, datetime.combine(day, hour), use_thumbnail=use_thumb)
                S["notice4"] = "Scheduled. It will publish automatically at that time."
                st.rerun()
            except StudioError as exc:
                st.error(str(exc))

# ------------------------------------------------------------------ queue
with tab_queue:
    posts = studio.posts(uid)
    if not posts:
        note("Nothing scheduled yet.", "info")
    flt = st.segmented_control("Show", ["all", "scheduled", "pending", "published", "failed"], default="all", key="q_flt") or "all"
    for p in posts:
        ds = display_status(p)
        if flt != "all" and ds != flt:
            continue
        with st.container(border=True):
            st.markdown(f"**{p['title']}**" + chip(ds, STATUS_CHIP[ds]) + (chip("DEMO", "warn") if p.get("is_demo") else ""),
                        unsafe_allow_html=True)
            st.caption(f"{p['video_filename']} · {p['privacy']} · {fmt_local(p['scheduled_at'], user['tz'])}")
            if p.get("youtube_url"):
                st.markdown(f"[Open on YouTube]({p['youtube_url']})")
            if p.get("note"):
                st.caption(p["note"])
            if p.get("error"):
                st.caption("Last problem: " + p["error"])
            b1, b2, b3 = st.columns([1, 1, 4])
            if p["status"] in ("scheduled", "failed"):
                with b1.popover("Edit"):
                    t = st.text_input("Title", p["title"], key=f"et{p['id']}")
                    d = st.text_area("Description", p["description"], key=f"ed{p['id']}")
                    g = st.text_input("Tags", p["tags"], key=f"eg{p['id']}")
                    pv = st.selectbox("Visibility", ["private", "unlisted", "public"],
                                      ["private", "unlisted", "public"].index(p["privacy"]), key=f"ep{p['id']}")
                    if st.button("Save changes", key=f"es{p['id']}"):
                        try:
                            studio.update_post(uid, p["id"], t, d, g, pv)
                            st.rerun()
                        except StudioError as exc:
                            st.error(str(exc))
            if p["status"] == "failed" and b2.button("Retry now", key=f"rt{p['id']}"):
                studio.retry_now(uid, p["id"])
                st.rerun()
            if p["status"] != "publishing" and b3.button("Delete", key=f"dl{p['id']}"):
                try:
                    studio.delete_post(uid, p["id"])
                    st.rerun()
                except StudioError as exc:
                    st.error(str(exc))
            if p.get("youtube_video_id") and not p.get("is_demo"):
                st.caption("Part 1 can read the comments on this video: copy the id " + p["youtube_video_id"]
                           + " into Part 1, 'Other ways to add comments'.")

# ------------------------------------------------------------------ channel
with tab_chan:
    section("YouTube channel")
    if acct:
        card(acct["channel_title"], "", chip("demo" if acct["provider"] == "demo" else "google", "warn" if acct["provider"] == "demo" else "good"),
             "Connected " + fmt_local(acct["connected_at"], user["tz"]))
        if st.button("Disconnect", key="disc"):
            studio.disconnect(uid)
            st.rerun()
    c1, c2 = st.columns(2)
    with c1:
        if studio.oauth:
            if st.button("Connect with Google", type="primary", key="gconn"):
                try:
                    st.link_button("Continue to Google", studio.auth_url(uid))
                except StudioError as exc:
                    st.error(str(exc))
        else:
            note("Google sign-in is not configured on this server yet.", "warn")
    with c2:
        if st.button("Use the demo channel", key="demo_conn"):
            studio.connect_demo(uid)
            st.rerun()
    with st.expander("Set up Google (one time)"):
        st.code(SETUP)
    section("Where files are kept")
    note("Cloudflare R2 is connected." if r2_configured() else
         "Using local disk. Add the four R2 settings (see README) to keep videos in Cloudflare R2.", "good" if r2_configured() else "info")
    st.caption("Background publisher: " + ("running" if worker.alive else "stopped")
               + ". On Streamlit Community Cloud the app sleeps when idle; run `python run_scheduler.py` on an always-on machine "
                 "for reliable timing.")
