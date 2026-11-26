"""Orchestration : vidéo → transcription → sélection → montage → file de publication."""
from __future__ import annotations

import html
import json
import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import schedule, selection as sel, source, transcribe
from .db import DB, now_iso
from .render import render_clip

log = logging.getLogger("clipper")


def creator_for(cfg: dict, name_or_url: str | None) -> dict:
    for c in cfg["creators"]:
        if name_or_url and (c.get("name") == name_or_url or c.get("url") == name_or_url):
            return c
    return {"name": name_or_url or "", "url": name_or_url or ""}


def make_caption(cfg: dict, clip: sel.Clip, creator: dict) -> str:
    cc = cfg["captions"]
    tags: list[str] = []
    for t in clip.hashtags + creator.get("hashtags", []) + cc["default_hashtags"]:
        if t.lower() not in (x.lower() for x in tags):
            tags.append(t)
    credit = creator.get("credit") or creator.get("name") or ""
    part_tag = f"(Partie {clip.part}/{clip.total})" if clip.total > 1 else ""
    hook = clip.title or clip.hook.capitalize()
    txt = cc["template"].format(hook=hook, part_tag=part_tag, creator=credit,
                                hashtags=" ".join(tags[:8]), title=clip.title)
    return "\n".join(line.rstrip() for line in txt.splitlines()).strip()


def process(cfg: dict, db: DB, target: str, creator_name: str | None = None, force: bool = False) -> list[int]:
    """Traite une vidéo (URL YouTube, ID ou fichier local). Renvoie les IDs de clips créés."""
    out_root = cfg.path("output_dir")
    work_root = cfg.path("data_dir") / "work"
    p = Path(target)
    creator = creator_for(cfg, creator_name)
    if p.exists():
        vi = source.local_video(p)
    else:
        vi = source.fetch_info(cfg, target)
        if not creator.get("name"):
            creator = creator_for(cfg, vi.channel) if any(c.get("name") == vi.channel for c in cfg["creators"]) \
                else {"name": vi.channel}
    row = db.video(vi.id)
    if row and row["status"] == "done" and not force:
        log.info("« %s » déjà traitée (utilise --force pour refaire)", vi.title)
        return []
    dc = cfg["download"]
    if vi.duration and not (dc["min_video_minutes"] * 60 <= vi.duration <= dc["max_video_minutes"] * 60):
        log.info("« %s » ignorée : durée %.1f min hors limites", vi.title, vi.duration / 60)
        db.upsert_video(vi.id, creator=creator.get("name"), title=vi.title, url=vi.url, status="skipped")
        return []
    db.upsert_video(vi.id, creator=creator.get("name"), title=vi.title, url=vi.url, status="processing",
                    info={"duration": vi.duration, "heatmap_points": len(vi.heatmap)})
    try:
        work = work_root / vi.id
        work.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            want_caps = True
            vi = source.download(cfg, vi, work, want_caps, cfg["transcription"].get("language"))
        if not vi.heatmap:
            log.info("Pas de courbe « moments les plus revus » disponible → sélection par l'IA seule")
        else:
            log.info("Courbe « moments les plus revus » : %d points", len(vi.heatmap))
        words = transcribe.transcribe(vi.path, cfg, vi.captions_path, work / "words.json")
        if not words:
            raise RuntimeError("Transcription vide (vidéo sans paroles ?)")
        sents = transcribe.sentences(words)
        clips = sel.select_clips(words, sents, vi.heatmap, cfg, vi.id, vi.duration or sents[-1]["e"],
                                 vi.title, creator.get("name", ""))
        if not clips:
            raise RuntimeError("Aucun moment exploitable trouvé")

        out_dir = out_root / f"{datetime.now():%Y-%m-%d}_{_slug(creator.get('name') or 'local')}_{vi.id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        records: list[dict] = []
        for i, c in enumerate(clips, 1):
            sfx = f"_p{c.part}-{c.total}" if c.total > 1 else ""
            mp4 = out_dir / f"clip{i:02d}{sfx}.mp4"
            log.info("Montage %d/%d : %s → %s (%.0fs)%s", i, len(clips), sel.fmt(c.start), sel.fmt(c.end),
                     c.duration, f" Partie {c.part}/{c.total}" if c.total > 1 else "")
            meta = render_clip(vi.path, c, words, cfg, mp4)
            caption = make_caption(cfg, c, creator)
            records.append({"path": str(mp4), "start": c.start, "end": c.end, "score": c.score,
                            "series_id": c.series_id, "part": c.part, "total": c.total, "hook": c.hook,
                            "caption": caption, "layout": meta["layout"], "text": c.text})
        status = "review" if cfg["schedule"].get("require_approval", True) else "queued"
        ordered = schedule.assign(cfg, records, db.last_scheduled())
        ids = []
        for r in ordered:
            cid = db.add_clip(video_id=vi.id, creator=creator.get("name"), path=r["path"], start=r["start"],
                              end=r["end"], score=r["score"], series_id=r["series_id"], part=r["part"],
                              total=r["total"], hook=r["hook"], caption=r["caption"], status=status,
                              scheduled_at=r["scheduled_at"])
            r["id"] = cid
            ids.append(cid)
        _write_manifest(cfg, out_dir, vi, ordered)
        db.upsert_video(vi.id, status="done", error=None)
        if not p.exists() and not cfg["download"].get("keep_source_videos", False):
            for f in work.glob("source.*"):
                f.unlink(missing_ok=True)
        log.info("✅ %d clips prêts dans %s", len(ids), out_dir)
        return ids
    except Exception as e:
        db.upsert_video(vi.id, status="error", error=str(e)[:500])
        raise


def _slug(s: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in s.lower()).strip("-")[:30] or "x"


def _write_manifest(cfg: dict, out_dir: Path, vi: source.VideoInfo, records: list[dict]) -> None:
    (out_dir / "clips.json").write_text(json.dumps({
        "video": {"id": vi.id, "title": vi.title, "url": vi.url},
        "clips": records}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# {vi.title}\n{vi.url}\n", "Ordre de publication conseillé :\n"]
    for r in records:
        lines.append(f"--- {Path(r['path']).name}  |  {schedule.fmt_local(cfg, r.get('scheduled_at'))}"
                     f"  |  score {r['score']:.2f}\n{r['caption']}\n")
    (out_dir / "legendes.txt").write_text("\n".join(lines), encoding="utf-8")


# --------------------------------------------------------------------- veille
def watch_once(cfg: dict, db: DB) -> list[int]:
    wc = cfg["watch"]
    created: list[int] = []
    for cr in cfg["creators"]:
        try:
            ids = source.latest_video_ids(cfg, cr["url"], int(wc.get("latest_n", 1)))
        except Exception as e:
            log.error("Chaîne %s inaccessible : %s", cr.get("name"), e)
            continue
        for vid in ids:
            row = db.video(vid)
            if row and row["status"] in ("done", "skipped"):
                continue
            try:
                vi = source.fetch_info(cfg, vid)
            except Exception as e:
                log.error("Vidéo %s inaccessible : %s", vid, e)
                continue
            age = vi.age_hours
            if age is not None and age > wc["max_video_age_days"] * 24:
                db.upsert_video(vid, creator=cr.get("name"), title=vi.title, url=vi.url, status="skipped")
                continue
            if not vi.heatmap and age is not None and age < wc["wait_for_heatmap_hours"]:
                log.info("« %s » publiée il y a %.1fh, j'attends la courbe des moments revus (max %sh)",
                         vi.title, age, wc["wait_for_heatmap_hours"])
                continue
            log.info("Nouvelle vidéo de %s : « %s »", cr.get("name"), vi.title)
            try:
                created += process(cfg, db, vi.url, cr.get("name"))
            except Exception as e:
                log.error("Echec sur « %s » : %s", vi.title, e)
    return created


# --------------------------------------------------------------------- publication
def publish_due(cfg: dict, db: DB, only_id: int | None = None, max_posts: int = 1) -> int:
    from .tiktok import TikTok, TikTokError

    mode = cfg["publish"]["mode"]
    now = now_iso()
    if only_id:
        rows = db.clips("id=? AND status IN ('queued','review','error')", (only_id,))
    else:
        rows = db.clips("status='queued' AND scheduled_at<=?", (now,))
    posted = 0
    for r in rows:
        if posted >= max_posts:
            break
        if r["part"] > 1:   # la partie précédente doit être publiée avant
            prev = db.clips("series_id=? AND part=?", (r["series_id"], r["part"] - 1))
            if prev and prev[0]["status"] != "posted":
                continue
        if mode == "manual":
            continue
        if not Path(r["path"]).exists():
            db.update_clip(r["id"], status="error", error="fichier introuvable")
            continue
        db.update_clip(r["id"], status="posting")
        try:
            tt = TikTok(cfg.path("data_dir"))
            pid = tt.publish(Path(r["path"]), r["caption"], cfg["publish"])
            st = tt.wait(pid)
            db.update_clip(r["id"], status="posted", publish_id=pid, posted_at=now_iso(),
                           error=None if st.get("status") != "PROCESSING" else "encore en traitement chez TikTok")
            log.info("📤 Clip %s publié (%s)", r["id"], st.get("status"))
            posted += 1
        except (TikTokError, OSError) as e:
            db.update_clip(r["id"], status="error", error=str(e)[:500])
            log.error("Publication du clip %s échouée : %s", r["id"], e)
    return posted


def approve(db: DB, ids: list[int] | None) -> int:
    rows = db.clips("status='review'") if not ids else [r for i in ids for r in db.clips("id=?", (i,))]
    n = 0
    for r in rows:
        if r["status"] in ("review", "error", "rejected"):
            db.update_clip(r["id"], status="queued", error=None)
            n += 1
    return n


def reject(db: DB, ids: list[int]) -> list[int]:
    """Rejette des clips. Les parties suivantes d'une série sont rejetées aussi
    (« Partie 2/3 » est incrusté dans la vidéo : publier une série incomplète casserait la cohérence)."""
    done: list[int] = []
    for i in ids:
        for r in db.clips("id=?", (i,)):
            for x in db.clips("series_id=? AND part>=? AND status!='posted'", (r["series_id"], r["part"])):
                db.update_clip(x["id"], status="rejected")
                done.append(x["id"])
    return sorted(set(done))


def reschedule(cfg: dict, db: DB) -> None:
    """Recalcule les horaires des clips en attente (ex : après en avoir rejeté)."""
    rows = [dict(r) for r in db.clips("status IN ('review','queued')")]
    posted = db.conn.execute("SELECT MAX(posted_at) m FROM clips WHERE status='posted'").fetchone()["m"]
    for r in schedule.assign(cfg, rows, posted):
        db.update_clip(r["id"], scheduled_at=r["scheduled_at"])


# --------------------------------------------------------------------- revue
def review_html(cfg: dict, db: DB, out: Path) -> Path:
    rows = db.clips("status IN ('review','queued','error','posted')")
    cards = []
    for r in rows:
        rel = Path(r["path"])
        try:
            rel = rel.relative_to(out.parent)
        except ValueError:
            pass
        badge = {"review": "à valider", "queued": "planifié", "error": "erreur", "posted": "publié"}[r["status"]]
        part = f"Partie {r['part']}/{r['total']}" if r["total"] > 1 else "Clip seul"
        cards.append(f"""
<div class="card {r['status']}">
  <video src="{html.escape(rel.as_posix())}" controls preload="metadata"></video>
  <div class="meta">
    <div class="row"><b>#{r['id']}</b><span class="badge">{badge}</span></div>
    <div class="row small">{html.escape(r['creator'] or '')} · {part} · score {r['score']:.2f}</div>
    <div class="row small">🕒 {schedule.fmt_local(cfg, r['scheduled_at'])}</div>
    <pre>{html.escape(r['caption'] or '')}</pre>
    {f'<div class="err">{html.escape(r["error"])}</div>' if r['error'] else ''}
    <code>python -m clipper approve {r['id']}</code> · <code>python -m clipper reject {r['id']}</code>
  </div>
</div>""")
    page = f"""<!doctype html><html lang="fr"><meta charset="utf-8"><title>Clips à valider</title>
<style>
body{{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:24px}}
h1{{font-size:22px}} .grid{{display:flex;flex-wrap:wrap;gap:18px}}
.card{{background:#1d1d1d;border-radius:14px;width:300px;overflow:hidden;border:2px solid #333}}
.card.review{{border-color:#ffe600}} .card.error{{border-color:#ff4d4d}} .card.posted{{opacity:.6}}
video{{width:300px;height:533px;background:#000;display:block}}
.meta{{padding:12px}} .row{{display:flex;justify-content:space-between;margin-bottom:4px}}
.small{{font-size:12px;color:#aaa}} .badge{{background:#333;padding:2px 8px;border-radius:9px;font-size:12px}}
pre{{white-space:pre-wrap;font-size:12px;background:#151515;padding:8px;border-radius:8px}}
code{{font-size:11px;color:#9cf}} .err{{color:#ff8080;font-size:12px}}
</style>
<h1>Clips ({len(rows)}) — valide tout : <code>python -m clipper approve --all</code></h1>
<div class="grid">{''.join(cards) or '<p>Aucun clip pour l’instant.</p>'}</div></html>"""
    out.write_text(page, encoding="utf-8")
    return out


def doctor(cfg: dict) -> list[tuple[str, bool, str]]:
    import importlib.util
    import os
    import subprocess

    checks = []
    ff = shutil.which("ffmpeg")
    checks.append(("ffmpeg", bool(ff), ff or "installe ffmpeg et ajoute-le au PATH"))
    if ff:
        filt = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        ok_ass = " ass " in filt
        checks.append(("ffmpeg + libass (sous-titres)", ok_ass, "ok" if ok_ass else "prends un build ffmpeg « full »"))
    for mod, why in [("yt_dlp", "pip install yt-dlp"), ("faster_whisper", "pip install faster-whisper"),
                     ("cv2", "pip install opencv-python"), ("anthropic", "pip install anthropic")]:
        ok = importlib.util.find_spec(mod) is not None
        checks.append((mod, ok, "ok" if ok else why))
    checks.append(("Clé ANTHROPIC_API_KEY", bool(os.environ.get("ANTHROPIC_API_KEY")),
                   "sans elle, sélection heuristique (moins bonne)"))
    checks.append(("Créateurs configurés", bool(cfg["creators"]), f"{len(cfg['creators'])} dans config.yaml"))
    if cfg["publish"]["mode"] == "tiktok":
        tok = (cfg.path("data_dir") / "tiktok_token.json").exists()
        checks.append(("Connexion TikTok", tok, "lance `python -m clipper tiktok-auth`"))
    return checks
