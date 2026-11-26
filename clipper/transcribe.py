"""Transcription mot par mot (faster-whisper ou sous-titres auto YouTube).

Format de sortie commun : liste de mots {"w": str, "s": float, "e": float}.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("clipper")


def from_youtube_json3(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    words: list[dict] = []
    for ev in data.get("events", []):
        if "segs" not in ev:
            continue
        t0 = ev.get("tStartMs", 0) / 1000
        dur = ev.get("dDurationMs", 0) / 1000
        for seg in ev["segs"]:
            txt = (seg.get("utf8") or "").strip()
            if not txt or txt == "\n":
                continue
            s = t0 + seg.get("tOffsetMs", 0) / 1000
            for i, w in enumerate(txt.split()):
                words.append({"w": w, "s": s + i * 0.05, "e": None, "_evend": t0 + dur})
    words.sort(key=lambda x: x["s"])
    for i, w in enumerate(words):
        nxt = words[i + 1]["s"] if i + 1 < len(words) else w["_evend"]
        w["e"] = round(max(w["s"] + 0.08, min(nxt, w["s"] + 1.2)), 3)
        w["s"] = round(w["s"], 3)
        w.pop("_evend", None)
    return words


def with_whisper(video: Path, cfg: dict) -> list[dict]:
    from faster_whisper import WhisperModel

    tc = cfg["transcription"]
    device = tc.get("device", "auto")
    compute = "int8" if device in ("cpu", "auto") else "float16"
    log.info("Transcription Whisper (%s) — ça peut prendre quelques minutes…", tc["whisper_model"])
    model = WhisperModel(tc["whisper_model"], device=device, compute_type=compute)
    segments, info = model.transcribe(
        str(video), language=tc.get("language"), word_timestamps=True,
        vad_filter=True, beam_size=5,
    )
    words: list[dict] = []
    for seg in segments:
        for w in seg.words or []:
            txt = w.word.strip()
            if txt:
                words.append({"w": txt, "s": round(w.start, 3), "e": round(w.end, 3)})
    log.info("Langue détectée : %s — %d mots", info.language, len(words))
    return words


def transcribe(video: Path, cfg: dict, captions: Path | None, cache: Path) -> list[dict]:
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    engine = cfg["transcription"]["engine"]
    words: list[dict] = []
    if engine == "youtube" and captions:
        words = from_youtube_json3(captions)
    else:
        try:
            words = with_whisper(video, cfg)
        except ImportError:
            if not captions:
                raise RuntimeError("faster-whisper non installé et pas de sous-titres YouTube")
            log.warning("faster-whisper absent → sous-titres automatiques YouTube")
            words = from_youtube_json3(captions)
    cache.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return words


# ---------------------------------------------------------------------------
END_PUNCT = (".", "!", "?", "…", "。", "！", "？")


def sentences(words: list[dict], max_pause: float = 0.8, max_len: float = 14.0) -> list[dict]:
    """Regroupe les mots en phrases (ponctuation, pauses, ou longueur max)."""
    out: list[dict] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        pause = (nxt["s"] - w["e"]) if nxt else 99
        dur = w["e"] - cur[0]["s"]
        if w["w"].endswith(END_PUNCT) or pause > max_pause or dur > max_len or nxt is None:
            out.append({
                "i": len(out),
                "s": cur[0]["s"],
                "e": w["e"],
                "text": " ".join(x["w"] for x in cur),
                "w0": i - len(cur) + 1,
                "w1": i,
                "pause_after": pause,
            })
            cur = []
    return out
