# Part 4 - Publishing Studio

Automated product video scheduling and YouTube publishing. Video generation is out of scope: you upload finished videos.

## What it does
| Requirement | Where |
|---|---|
| Register, log in, manage projects | `src/studio/auth.py`, page `4_Publishing_Studio.py` (scrypt hashing, lockout after 5 failures) |
| Multi-angle product images + details | Library tab; images are validated, auto-rotated, EXIF/GPS stripped |
| YouTube Data API + Google OAuth 2.0 | `youtube_oauth.py`, `youtube_publisher.py`; tokens encrypted at rest (Fernet) |
| Video upload to Cloudflare R2 (free tier) | `storage.py` (`R2Storage`; local disk fallback) |
| Date/time scheduling + background publish | `scheduler.py` (`Worker` thread, `run_scheduler.py` for an always-on machine) |
| Title, description, tags, thumbnail, visibility; link + status | publisher uploads resumably; Queue tab shows the link |
| Dashboard | Queue tab: scheduled / pending / published / failed, edit, delete, retry |

## Link to Parts 1-3
Schedule tab suggests titles, description and tags from Part 1 liked aspects and Part 3 audience needs (placeholders in `[brackets]` must be filled). Published video ids can be fed to Part 1 to read the comments.

## Setup
1. `pip install -r requirements.txt` (add `boto3` for R2).
2. Google: follow the "Set up Google" box on the Channel tab (enable YouTube Data API v3, OAuth consent screen with yourself as Test user, Web client, redirect URI `http://localhost:8501/Publishing_Studio`). Put the id/secret in `.env` or `.streamlit/secrets.toml`.
3. R2 (optional): create a bucket and API token, set `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`.
4. `streamlit run app.py` -> Publish. Without Google, use the demo channel (nothing uploaded, links marked DEMO).
5. Always-on publishing: `python run_scheduler.py` (or `--once` from cron).

## Honest limits
- Live Google OAuth and R2 were not exercised in development (no credentials); both are covered by offline tests with fake HTTP/S3 clients.
- Google apps in Testing mode only allow listed test users; unverified apps may start private-only. Default quota is 10,000 units/day.
- Streamlit Community Cloud sleeps when idle, so the in-app worker only runs while the app is awake; use `run_scheduler.py` elsewhere.
- If the process crashes mid-upload, a post may be retried after 45 minutes, which can in rare cases duplicate a video.
