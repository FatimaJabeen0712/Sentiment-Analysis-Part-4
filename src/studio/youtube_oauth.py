"""Google OAuth 2.0 (authorization-code flow) for connecting a user's YouTube channel.

Uses plain HTTPS calls (``requests``) so it can be tested with a fake session. Nothing here stores
tokens; see service.py (encrypted at rest) and ``TokenManager`` in scheduler.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

import requests

from config import get_secret
from .db import to_iso, utcnow

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNEL_URL = "https://www.googleapis.com/youtube/v3/channels"
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
SCOPES = [UPLOAD_SCOPE, READ_SCOPE]
TIMEOUT = 30

SETUP = """\
1. Google Cloud Console -> create a project -> APIs & Services -> Library -> enable "YouTube Data API v3".
2. APIs & Services -> OAuth consent screen: User type External, add your own Google account as a Test user.
3. Credentials -> Create credentials -> OAuth client ID -> type "Web application".
   Authorized redirect URI: the address of this app, e.g. http://localhost:8501/Publishing_Studio
4. Put the client ID and secret in .env (GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET) and the same
   redirect URI in GOOGLE_OAUTH_REDIRECT_URI, then restart the app.
While the app is in "Testing" mode Google limits it to the test users you list and expires their refresh
tokens after 7 days; reconnect when asked."""


class OAuthError(Exception):
    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code

    @property
    def revoked(self) -> bool:
        return self.code == "invalid_grant"


@dataclass
class OAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str

    @classmethod
    def from_secrets(cls) -> "OAuthConfig | None":
        cid, sec, uri = (get_secret("GOOGLE_OAUTH_CLIENT_ID"), get_secret("GOOGLE_OAUTH_CLIENT_SECRET"),
                         get_secret("GOOGLE_OAUTH_REDIRECT_URI"))
        return cls(cid, sec, uri) if cid and sec and uri else None


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: str
    scope: str


def build_auth_url(cfg: OAuthConfig, state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "response_type": "code", "client_id": cfg.client_id, "redirect_uri": cfg.redirect_uri,
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "true", "state": state})


def _token_from(resp, fallback_refresh: str | None = None) -> TokenSet:
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or "access_token" not in data:
        code = data.get("error", "")
        raise OAuthError(f"Google refused the request ({code or resp.status_code}).", code)
    exp = utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)))
    return TokenSet(data["access_token"], data.get("refresh_token") or fallback_refresh, to_iso(exp),
                    data.get("scope", ""))


def exchange_code(cfg: OAuthConfig, code: str, http=requests) -> TokenSet:
    resp = http.post(TOKEN_URL, data={"code": code, "client_id": cfg.client_id, "client_secret": cfg.client_secret,
                                      "redirect_uri": cfg.redirect_uri, "grant_type": "authorization_code"},
                     timeout=TIMEOUT)
    tokens = _token_from(resp)
    if UPLOAD_SCOPE not in tokens.scope.split():
        raise OAuthError("Upload permission was not granted. Connect again and tick the YouTube upload box.",
                         "scope_missing")
    if not tokens.refresh_token:
        raise OAuthError("Google did not return a refresh token. Remove this app at "
                         "myaccount.google.com/permissions and connect again.", "no_refresh_token")
    return tokens


def refresh_access_token(cfg: OAuthConfig, refresh_token: str, http=requests) -> TokenSet:
    resp = http.post(TOKEN_URL, data={"client_id": cfg.client_id, "client_secret": cfg.client_secret,
                                      "refresh_token": refresh_token, "grant_type": "refresh_token"},
                     timeout=TIMEOUT)
    return _token_from(resp, fallback_refresh=refresh_token)


def revoke(token: str, http=requests) -> None:
    try:
        http.post(REVOKE_URL, params={"token": token}, timeout=TIMEOUT)
    except requests.RequestException:
        pass  # best effort; the local copy is deleted regardless


def fetch_channel(access_token: str, http=requests) -> dict:
    resp = http.get(CHANNEL_URL, params={"part": "snippet", "mine": "true"},
                    headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise OAuthError(f"Could not read the channel ({resp.status_code}).")
    items = resp.json().get("items") or []
    if not items:
        raise OAuthError("This Google account has no YouTube channel. Create one at youtube.com first.",
                         "no_channel")
    return {"id": items[0]["id"], "title": items[0]["snippet"]["title"]}
