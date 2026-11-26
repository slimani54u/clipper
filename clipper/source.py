"""Récupération des vidéos YouTube : dernières vidéos d'une chaîne, téléchargement,
courbe "moments les plus revus" (heatmap) et sous-titres automatiques."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("clipper")


@dataclass
class VideoInfo:
    id: str
    title: str
    url: str
    channel: str
    duration: float
    upload_ts: float | None
    heatmap: list[dict] = field(default_factory=list)   # [{start_time, end_time, value}]
    path: Path | None = None
    captions_path: Path | None = None

    @property
    def age_hours(self) -> float | None:
        if not self.upload_ts:
            return None
        return (datetime.now(timezone.utc).timestamp() - self.upload_ts) / 3600


def _ydl_opts(cfg: dict, **extra) -> dict:
    opts = {"quiet": True, "no_warnings": True, "noprogress": True}
    browser = cfg["download"].get("cookies_from_browser")
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    opts.update(extra)
    return opts


def channel_videos_url(url: str) -> str:
    """Accepte @handle, URL de chaîne ou URL /videos et renvoie l'onglet Vidéos (pas les Shorts)."""
    url = url.strip()
    if url.startswith("@"):
        url = f"https://www.youtube.com/{url}"
    if "youtube.com" in url and "/watch" not in url:
        url = url.rstrip("/")
        for tab in ("/videos", "/shorts", "/streams", "/featured"):
            if url.endswith(tab):
                url = url[: -len(tab)]
        url += "/videos"
    return url


def latest_video_ids(cfg: dict, channel_url: str, n: int = 1) -> list[str]:
    import yt_dlp

    opts = _ydl_opts(cfg, extract_flat="in_playlist", playlistend=max(n + 3, 5))
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(channel_videos_url(channel_url), download=False)
    ids = []
    for e in info.get("entries") or []:
        if not e or not e.get("id"):
            continue
        if e.get("live_status") in ("is_upcoming", "is_live"):
            continue
        ids.append(e["id"])
        if len(ids) >= n:
            break
    return ids


def fetch_info(cfg: dict, url_or_id: str) -> VideoInfo:
    import yt_dlp

    url = url_or_id if url_or_id.startswith("http") else f"https://www.youtube.com/watch?v={url_or_id}"
    with yt_dlp.YoutubeDL(_ydl_opts(cfg)) as ydl:
        info = ydl.extract_info(url, download=False)
    return VideoInfo(
        id=info["id"],
        title=info.get("title") or info["id"],
        url=info.get("webpage_url") or url,
        channel=info.get("channel") or info.get("uploader") or "",
        duration=float(info.get("duration") or 0),
        upload_ts=info.get("timestamp") or info.get("release_timestamp"),
        heatmap=info.get("heatmap") or [],
    )


def download(cfg: dict, vi: VideoInfo, workdir: Path, want_captions: bool, lang: str | None) -> VideoInfo:
    import yt_dlp

    workdir.mkdir(parents=True, exist_ok=True)
    existing = list(workdir.glob("source.*"))
    existing = [p for p in existing if p.suffix in (".mp4", ".mkv", ".webm")]
    h = int(cfg["download"]["max_height"])
    opts = _ydl_opts(
        cfg,
        format=f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b",
        merge_output_format="mp4",
        outtmpl=str(workdir / "source.%(ext)s"),
        writeautomaticsub=want_captions,
        writesubtitles=want_captions,
        subtitleslangs=[f"{lang}.*", lang] if lang else ["fr.*", "en.*", ".*-orig"],
        subtitlesformat="json3",
        skip_download=bool(existing),
    )
    log.info("Téléchargement de « %s »…", vi.title)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([vi.url])
    vids = [p for p in workdir.glob("source.*") if p.suffix in (".mp4", ".mkv", ".webm")]
    if not vids:
        raise RuntimeError("Téléchargement échoué : aucun fichier vidéo produit")
    vi.path = vids[0]
    subs = sorted(workdir.glob("source*.json3"))
    vi.captions_path = subs[0] if subs else None
    return vi


def local_video(path: Path) -> VideoInfo:
    """Vidéo fournie directement (ex : fichier source donné par une campagne)."""
    import subprocess

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    dur = float(json.loads(out.stdout)["format"]["duration"])
    vid = "local_" + "".join(c if c.isalnum() else "_" for c in path.stem)[:40]
    heat = []
    side = path.with_suffix(".heatmap.json")       # optionnel : courbe fournie à côté du fichier
    if side.exists():
        heat = json.loads(side.read_text(encoding="utf-8"))
    return VideoInfo(id=vid, title=path.stem, url=str(path), channel="", duration=dur,
                     upload_ts=None, heatmap=heat, path=path)
