"""Chargement de la configuration (config.yaml + .env)."""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "creators": [],                 # liste de {name, url, handle_tiktok?, hashtags?}
    "output_dir": "output",
    "data_dir": "data",
    "download": {
        "max_height": 1080,
        "max_video_minutes": 180,
        "min_video_minutes": 3,
        "cookies_from_browser": None,   # ex: "chrome" si YouTube demande une connexion
        "keep_source_videos": False,    # supprime la vidéo source une fois les clips faits
    },
    "watch": {
        "check_every_minutes": 60,
        "latest_n": 1,                 # combien de vidéos récentes regarder par chaîne
        "wait_for_heatmap_hours": 6,   # attend que la courbe "moments les plus revus" existe
        "max_video_age_days": 7,
    },
    "transcription": {
        "engine": "whisper",           # whisper | youtube (sous-titres auto, plus rapide)
        "whisper_model": "small",      # tiny | base | small | medium | large-v3
        "language": None,              # None = détection auto, sinon "fr", "en"...
        "device": "auto",              # auto | cpu | cuda
    },
    "selection": {
        "min_clip_seconds": 55,
        "max_clip_seconds": 75,
        "max_story_seconds": 210,      # un moment plus long est découpé en Partie 1/2/3
        "max_clips_per_video": 8,
        "heatmap_weight": 0.45,        # poids de la courbe YouTube vs l'IA
        "llm": {
            "enabled": True,
            "model": "claude-sonnet-5-5",
            "language_out": "fr",
        },
    },
    "render": {
        "mode": "auto",                # auto | crop (suit le visage) | blur (vidéo entière + fond flou)
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "crf": 20,
        "preset": "veryfast",
        "loudnorm": True,
        "font": "Arial Black",
        "font_size": 84,
        "highlight_color": "#FFE600",
        "words_per_caption": 3,
        "subtitle_position": 0.70,     # 0 = haut, 1 = bas
        "hook_seconds": 3.0,
        "show_part_label": True,
        "uppercase": True,
        "hook_on_every_part": True,
        "end_card_seconds": 2.5,
    },
    "captions": {
        "template": "{hook} {part_tag}\n\n🎥 {creator}\n{hashtags}",
        "default_hashtags": ["#fyp", "#pourtoi", "#clip"],
    },
    "schedule": {
        "timezone": "Europe/Paris",
        "slots": ["12:30", "18:00", "21:15"],
        "jitter_minutes": 20,
        "min_gap_hours": 2.5,
        "require_approval": True,      # les clips attendent ta validation avant publication
    },
    "publish": {
        "mode": "manual",              # manual | tiktok
        "privacy_level": "PUBLIC_TO_EVERYONE",
        "disable_comment": False,
        "disable_duet": False,
        "disable_stitch": False,
        "is_aigc": False,
    },
}


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Config(dict):
    @property
    def root(self) -> Path:
        return Path(self["_root"])

    def path(self, key: str) -> Path:
        p = Path(self[key])
        if not p.is_absolute():
            p = self.root / p
        p.mkdir(parents=True, exist_ok=True)
        return p


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    user: dict = {}
    if cfg_path.exists():
        user = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    load_env(cfg_path.parent / ".env")
    cfg = Config(_deep_merge(DEFAULTS, user))
    cfg["_root"] = str(cfg_path.parent.resolve())
    return cfg
