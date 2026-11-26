"""Publication TikTok via l'API officielle (Content Posting API — Direct Post).

Pré-requis : une appli sur developers.tiktok.com avec Login Kit + Content Posting API,
les scopes `user.info.basic` et `video.publish`, et une redirect URI enregistrée.
Tant que l'appli n'est pas auditée par TikTok, les vidéos sont publiées en PRIVÉ
(SELF_ONLY) : tu les passes en public depuis l'appli TikTok.
"""
from __future__ import annotations

import json
import logging
import math
import os
import secrets
import time
import urllib.parse
from pathlib import Path

import requests

log = logging.getLogger("clipper")
API = "https://open.tiktokapis.com/v2"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
SCOPES = "user.info.basic,video.publish"


class TikTokError(RuntimeError):
    pass


def _env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise TikTokError(f"Variable {name} manquante dans .env")
    return v


class TikTok:
    def __init__(self, data_dir: Path):
        self.token_file = data_dir / "tiktok_token.json"

    # ------------------------------------------------------------- OAuth
    def auth_url(self) -> tuple[str, str]:
        state = secrets.token_urlsafe(16)
        q = {
            "client_key": _env("TIKTOK_CLIENT_KEY"),
            "scope": SCOPES,
            "response_type": "code",
            "redirect_uri": _env("TIKTOK_REDIRECT_URI"),
            "state": state,
        }
        return AUTH_URL + "?" + urllib.parse.urlencode(q), state

    def exchange(self, redirected_url_or_code: str) -> dict:
        code = redirected_url_or_code.strip()
        if code.startswith("http"):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(code).query)
            if "error" in qs:
                raise TikTokError(f"Autorisation refusée : {qs.get('error_description', qs['error'])}")
            code = qs.get("code", [""])[0]
        if not code:
            raise TikTokError("Code d'autorisation introuvable dans l'URL")
        r = requests.post(f"{API}/oauth/token/", data={
            "client_key": _env("TIKTOK_CLIENT_KEY"),
            "client_secret": _env("TIKTOK_CLIENT_SECRET"),
            "code": urllib.parse.unquote(code),
            "grant_type": "authorization_code",
            "redirect_uri": _env("TIKTOK_REDIRECT_URI"),
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        return self._save(r)

    def _save(self, r: requests.Response) -> dict:
        d = r.json()
        if "access_token" not in d:
            raise TikTokError(f"Echec du token : {d}")
        d["obtained_at"] = int(time.time())
        self.token_file.write_text(json.dumps(d, indent=2), encoding="utf-8")
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass
        return d

    def token(self) -> str:
        if not self.token_file.exists():
            raise TikTokError("Pas connecté à TikTok : lance `python -m clipper tiktok-auth`")
        d = json.loads(self.token_file.read_text(encoding="utf-8"))
        if time.time() > d["obtained_at"] + int(d.get("expires_in", 86400)) - 300:
            log.info("Rafraîchissement du token TikTok…")
            r = requests.post(f"{API}/oauth/token/", data={
                "client_key": _env("TIKTOK_CLIENT_KEY"),
                "client_secret": _env("TIKTOK_CLIENT_SECRET"),
                "grant_type": "refresh_token",
                "refresh_token": d["refresh_token"],
            }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
            d = self._save(r)
        return d["access_token"]

    # ------------------------------------------------------------- API
    def _post(self, path: str, body: dict) -> dict:
        r = requests.post(f"{API}{path}", json=body, timeout=60, headers={
            "Authorization": f"Bearer {self.token()}",
            "Content-Type": "application/json; charset=UTF-8",
        })
        d = r.json() if r.content else {}
        err = (d.get("error") or {})
        if r.status_code >= 400 or (err.get("code") not in (None, "ok")):
            raise TikTokError(f"{path} → HTTP {r.status_code} {err.get('code')}: {err.get('message')}")
        return d.get("data", {})

    def creator_info(self) -> dict:
        return self._post("/post/publish/creator_info/query/", {})

    def publish(self, video: Path, caption: str, opts: dict) -> str:
        info = self.creator_info()
        allowed = info.get("privacy_level_options") or ["SELF_ONLY"]
        privacy = opts.get("privacy_level", "PUBLIC_TO_EVERYONE")
        if privacy not in allowed:
            fallback = "SELF_ONLY" if "SELF_ONLY" in allowed else allowed[0]
            log.warning("Confidentialité %s non autorisée par TikTok (appli non auditée ?) → %s", privacy, fallback)
            privacy = fallback
        max_dur = info.get("max_video_post_duration_sec")
        size = video.stat().st_size
        chunk = size if size <= 64 * 1024 * 1024 else 10 * 1024 * 1024
        total_chunks = max(1, math.floor(size / chunk))
        body = {
            "post_info": {
                "title": caption[:2200],
                "privacy_level": privacy,
                "disable_comment": bool(opts.get("disable_comment") or info.get("comment_disabled")),
                "disable_duet": bool(opts.get("disable_duet") or info.get("duet_disabled")),
                "disable_stitch": bool(opts.get("disable_stitch") or info.get("stitch_disabled")),
                "video_cover_timestamp_ms": 1500,
                "is_aigc": bool(opts.get("is_aigc", False)),
            },
            "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                            "chunk_size": chunk, "total_chunk_count": total_chunks},
        }
        if max_dur:
            log.debug("Durée max autorisée : %ss", max_dur)
        d = self._post("/post/publish/video/init/", body)
        publish_id, upload_url = d["publish_id"], d["upload_url"]
        with open(video, "rb") as f:
            for i in range(total_chunks):
                first = i * chunk
                data = f.read(chunk if i < total_chunks - 1 else size - first)
                last = first + len(data) - 1
                r = requests.put(upload_url, data=data, timeout=300, headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {first}-{last}/{size}",
                })
                if r.status_code not in (200, 201, 206):
                    raise TikTokError(f"Upload échoué (morceau {i + 1}) : HTTP {r.status_code} {r.text[:200]}")
        return publish_id

    def status(self, publish_id: str) -> dict:
        return self._post("/post/publish/status/fetch/", {"publish_id": publish_id})

    def wait(self, publish_id: str, timeout: int = 300) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = self.status(publish_id)
            s = st.get("status")
            if s in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
                return st
            if s == "FAILED":
                raise TikTokError(f"Publication refusée par TikTok : {st.get('fail_reason')}")
            time.sleep(6)
        return {"status": "PROCESSING"}
