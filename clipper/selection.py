"""Choix des meilleurs moments : courbe YouTube "moments les plus revus" + IA,
découpe propre sur les fins de phrases, et regroupement en séries (Partie 1/2/3)."""
from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass, field

log = logging.getLogger("clipper")

CONNECTORS = {
    "et", "mais", "donc", "alors", "parce", "car", "puis", "ensuite", "ou", "enfin", "bref",
    "and", "but", "so", "because", "then", "or", "also", "anyway",
}


@dataclass
class Moment:
    s0: int                    # index phrase début
    s1: int                    # index phrase fin (inclus)
    llm_score: float = 50.0    # 0-100
    hook: str = ""
    title: str = ""
    hashtags: list[str] = field(default_factory=list)
    why: str = ""


@dataclass
class Clip:
    start: float
    end: float
    score: float
    hook: str
    title: str
    hashtags: list[str]
    text: str
    series_id: str = ""
    part: int = 1
    total: int = 1

    @property
    def duration(self) -> float:
        return self.end - self.start


# --------------------------------------------------------------------- heatmap
def heat_mean(heatmap: list[dict], a: float, b: float) -> float:
    if not heatmap or b <= a:
        return 0.0
    acc = 0.0
    for h in heatmap:
        ov = min(b, h["end_time"]) - max(a, h["start_time"])
        if ov > 0:
            acc += ov * float(h["value"])
    return acc / (b - a)


def heat_peaks(heatmap: list[dict], k: int = 8) -> list[dict]:
    if not heatmap:
        return []
    top = sorted(heatmap, key=lambda h: h["value"], reverse=True)
    peaks: list[dict] = []
    for h in top:
        if all(abs(h["start_time"] - p["start_time"]) > 45 for p in peaks):
            peaks.append(h)
        if len(peaks) >= k:
            break
    return sorted(peaks, key=lambda h: h["start_time"])


def fmt(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


# --------------------------------------------------------------------- IA
PROMPT = """Tu es un monteur expert en clips viraux TikTok. Voici la transcription numérotée d'une vidéo YouTube.
Chaque ligne : [index] horodatage texte.

Titre de la vidéo : {title}
Créateur : {creator}
{peaks}
Trouve les {n} MEILLEURS moments à transformer en clips TikTok verticaux.

Règles :
- Un moment = une plage de phrases [start, end] (indices inclus).
- Durée visée : {min_s}-{max_s} secondes. Une histoire qui a vraiment besoin de plus peut aller jusqu'à {story_s} s : elle sera publiée en plusieurs parties (Partie 1, 2, 3), donc elle doit rester captivante d'un bout à l'autre.
- Le moment doit être compréhensible SANS le reste de la vidéo.
- La 1re phrase doit accrocher (question, affirmation choc, début d'histoire, tension). Jamais un début au milieu d'une idée ("et donc", "mais du coup"...).
- La dernière phrase doit conclure (chute, punchline, réponse, révélation). Jamais coupé en plein milieu.
- Privilégie : réactions fortes, révélations, humour, conflits, conseils concrets, chiffres surprenants, moments que les gens repartageraient.
- Les pics de revisionnage YouTube (si donnés) sont un signal fort : les gens ont revu ces passages.
- Les moments ne doivent pas se chevaucher.
- Si plusieurs passages qui se suivent racontent LA MÊME histoire, donne-les comme UN SEUL moment (il sera découpé en Partie 1, 2, 3). Ne découpe jamais toi-même une histoire en plusieurs moments.

Pour chaque moment, donne :
- "start", "end" : indices des phrases
- "score" : potentiel viral de 0 à 100 (sois exigeant, un moment moyen = 40)
- "hook" : texte d'accroche affiché à l'écran les 3 premières secondes, en {lang}, MAJUSCULES, 3 à 7 mots, sans emoji, qui donne envie de rester sans spoiler la chute
- "title" : légende TikTok courte et intrigante en {lang} (max 100 caractères)
- "hashtags" : 3 à 5 hashtags pertinents (avec #)
- "why" : une phrase sur pourquoi ça va marcher

Réponds UNIQUEMENT avec du JSON : {{"moments": [...]}}

Transcription :
{transcript}
"""


def llm_moments(sents: list[dict], heatmap: list[dict], cfg: dict, title: str, creator: str) -> list[Moment] | None:
    sc = cfg["selection"]
    if not sc["llm"].get("enabled") or not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except ImportError:
        log.warning("Paquet 'anthropic' absent → sélection sans IA")
        return None

    peaks = heat_peaks(heatmap)
    peak_txt = ""
    if peaks:
        peak_txt = "Pics de revisionnage YouTube (0-1) : " + ", ".join(
            f"{fmt(p['start_time'])}-{fmt(p['end_time'])} ({p['value']:.2f})" for p in peaks) + "\n"
    transcript = "\n".join(f"[{s['i']}] {fmt(s['s'])} {s['text']}" for s in sents)
    prompt = PROMPT.format(
        title=title, creator=creator or "inconnu", peaks=peak_txt,
        n=sc["max_clips_per_video"] + 4, min_s=sc["min_clip_seconds"], max_s=sc["max_clip_seconds"],
        story_s=sc["max_story_seconds"], lang="français" if sc["llm"]["language_out"] == "fr" else sc["llm"]["language_out"],
        transcript=transcript,
    )
    client = anthropic.Anthropic()
    log.info("Analyse IA de la transcription (%d phrases)…", len(sents))
    try:
        msg = client.messages.create(
            model=sc["llm"]["model"], max_tokens=4000,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:  # réseau, quota, modèle…
        log.warning("Appel IA échoué (%s) → sélection sans IA", e)
        return None
    raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        log.warning("Réponse IA illisible → sélection sans IA")
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        log.warning("JSON IA invalide → sélection sans IA")
        return None
    out: list[Moment] = []
    n = len(sents)
    for d in data.get("moments", []):
        try:
            a, b = int(d["start"]), int(d["end"])
        except (KeyError, ValueError, TypeError):
            continue
        a, b = max(0, min(a, b)), min(n - 1, max(a, b))
        tags = [t if t.startswith("#") else f"#{t}" for t in d.get("hashtags", []) if isinstance(t, str)]
        out.append(Moment(a, b, float(d.get("score", 50)), str(d.get("hook", "")).strip(),
                          str(d.get("title", "")).strip(), [t.replace(" ", "") for t in tags], str(d.get("why", ""))))
    return out


# --------------------------------------------------------------------- sans IA
def heuristic_moments(sents: list[dict], heatmap: list[dict], cfg: dict) -> list[Moment]:
    sc = cfg["selection"]
    mn, mx = sc["min_clip_seconds"], sc["max_clip_seconds"]
    out: list[Moment] = []
    for a in range(len(sents)):
        first = sents[a]["text"].lower().split()
        if first and first[0].strip(",.") in CONNECTORS:
            continue
        for b in range(a, len(sents)):
            dur = sents[b]["e"] - sents[a]["s"]
            if dur > mx:
                break
            if dur < mn:
                continue
            text = " ".join(s["text"] for s in sents[a:b + 1])
            nwords = len(text.split())
            density = min(1.0, nwords / dur / 3.0)                     # ~3 mots/s = débit vivant
            punch = min(1.0, (text.count("?") + text.count("!")) / 4)
            ends_clean = 1.0 if sents[b]["text"].endswith((".", "!", "?")) else 0.4
            score = 100 * (0.45 * density + 0.30 * punch + 0.25 * ends_clean)
            first_words = sents[a]["text"].split()
            hook = " ".join(first_words[:7]).upper().rstrip(",.") + ("…" if len(first_words) > 7 else "")
            out.append(Moment(a, b, score, hook, sents[a]["text"][:90], []))
    return out


# --------------------------------------------------------------------- assemblage
def _bounds(sents: list[dict], a: int, b: int, video_dur: float) -> tuple[float, float]:
    s = max(0.0, sents[a]["s"] - 0.15)
    nxt = sents[b + 1]["s"] if b + 1 < len(sents) else video_dur
    e = min(video_dur, sents[b]["e"] + 0.35, max(sents[b]["e"], nxt - 0.05))
    return s, e


def _fit(m: Moment, sents: list[dict], cfg: dict, video_dur: float, extend: bool) -> Moment:
    """Raccourcit un moment trop long (et, sans IA, rallonge un moment trop court), sur des phrases entières.
    Les bornes choisies par l'IA ne sont jamais rallongées : on ne déborde pas sur un autre sujet."""
    sc = cfg["selection"]
    a, b = m.s0, m.s1
    dur = lambda: sents[b]["e"] - sents[a]["s"]  # noqa: E731
    while extend and dur() < sc["min_clip_seconds"] and b + 1 < len(sents) and \
            sents[b + 1]["e"] - sents[a]["s"] <= sc["max_clip_seconds"]:
        b += 1
    while dur() > sc["max_story_seconds"] and b > a:
        b -= 1
    m.s0, m.s1 = a, b
    return m


def _split(sents: list[dict], a: int, b: int, max_s: float) -> list[tuple[int, int]]:
    total = sents[b]["e"] - sents[a]["s"]
    if total <= max_s or a == b:
        return [(a, b)]
    n = math.ceil(total / max_s)
    target = total / n
    parts: list[tuple[int, int]] = []
    start = a
    for _ in range(n - 1):
        best, best_err = None, 1e9
        for j in range(start, b):
            d = sents[j]["e"] - sents[start]["s"]
            if d > max_s:
                break
            # préfère couper après une phrase qui finit vraiment (ponctuation / pause)
            clean = sents[j]["text"].endswith((".", "!", "?", "…")) or sents[j]["pause_after"] > 0.6
            err = abs(d - target) - (4.0 if clean else 0.0)
            if err < best_err:
                best, best_err = j, err
        if best is None:
            best = start
        parts.append((start, best))
        start = best + 1
        if start > b:
            break
    if start <= b:
        parts.append((start, b))
    return parts


def select_clips(words: list[dict], sents: list[dict], heatmap: list[dict], cfg: dict,
                 video_id: str, video_dur: float, title: str = "", creator: str = "") -> list[Clip]:
    sc = cfg["selection"]
    if not sents:
        return []
    moments = llm_moments(sents, heatmap, cfg, title, creator)
    used_llm = moments is not None and len(moments) > 0
    if not used_llm:
        moments = heuristic_moments(sents, heatmap, cfg)
        log.info("Sélection heuristique (%d candidats)", len(moments))

    hw = sc["heatmap_weight"] if heatmap else 0.0
    scored: list[tuple[float, Moment]] = []
    heats = []
    for m in moments:
        m = _fit(m, sents, cfg, video_dur, extend=not used_llm)
        s, e = _bounds(sents, m.s0, m.s1, video_dur)
        heats.append(heat_mean(heatmap, s, e))
        scored.append((0.0, m))
    hmax = max(heats) if heats and max(heats) > 0 else 1.0
    scored = [((1 - hw) * m.llm_score / 100 + hw * (h / hmax), m) for (_, m), h in zip(scored, heats)]
    scored.sort(key=lambda x: x[0], reverse=True)

    # non-chevauchement + quota de clips
    chosen: list[tuple[float, Moment, list[tuple[int, int]]]] = []
    budget = sc["max_clips_per_video"]
    for score, m in scored:
        if budget <= 0:
            break
        if any(not (m.s1 < c.s0 or m.s0 > c.s1) for _, c, _ in chosen):
            continue
        parts = _split(sents, m.s0, m.s1, sc["max_clip_seconds"])
        if len(parts) > budget:
            continue
        chosen.append((score, m, parts))
        budget -= len(parts)

    # construction des clips : une série = une même histoire découpée en parties
    chosen.sort(key=lambda x: x[1].s0)
    clips: list[Clip] = []
    for n, (score, m, parts) in enumerate(chosen, 1):
        sid = f"{video_id}-s{n}"
        for (a, b) in parts:
            s, e = _bounds(sents, a, b, video_dur)
            text = " ".join(x["text"] for x in sents[a:b + 1])
            clips.append(Clip(s, e, round(score, 4), m.hook, m.title, m.hashtags, text, sid))
    # numérotation Partie x/N
    by_series: dict[str, list[Clip]] = {}
    for c in clips:
        by_series.setdefault(c.series_id, []).append(c)
    for lst in by_series.values():
        for i, c in enumerate(lst, 1):
            c.part, c.total = i, len(lst)
            c.score = max(x.score for x in lst)
    log.info("%d clips retenus (%d séries)%s", len(clips), len(by_series), " — IA" if used_llm else "")
    return clips
