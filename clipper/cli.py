"""Interface en ligne de commande : python -m clipper <commande>"""
from __future__ import annotations

import argparse
import logging
import sys
import time
import webbrowser

from . import pipeline, schedule
from .config import load_config
from .db import DB

log = logging.getLogger("clipper")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="clipper", description="Clips TikTok automatiques à partir de YouTube")
    ap.add_argument("-c", "--config", help="chemin de config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("clip", help="traite une vidéo (URL YouTube ou fichier local)")
    p.add_argument("target")
    p.add_argument("--creator", help="nom du créateur (tel que dans config.yaml)")
    p.add_argument("--force", action="store_true", help="retraite même si déjà fait")

    sub.add_parser("watch", help="vérifie une fois les nouvelles vidéos des créateurs")
    p = sub.add_parser("run", help="mode automatique : veille + publication en boucle")
    p.add_argument("--once", action="store_true")
    sub.add_parser("review", help="ouvre la page de validation des clips")
    p = sub.add_parser("approve", help="valide des clips pour publication")
    p.add_argument("ids", nargs="*", type=int)
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("reject", help="rejette des clips")
    p.add_argument("ids", nargs="+", type=int)
    sub.add_parser("queue", help="affiche la file de publication")
    sub.add_parser("reschedule", help="recalcule les horaires des clips en attente")
    p = sub.add_parser("publish", help="publie les clips dont l'heure est passée")
    p.add_argument("--id", type=int, help="publie ce clip tout de suite")
    sub.add_parser("tiktok-auth", help="connecte ton compte TikTok")
    sub.add_parser("doctor", help="vérifie l'installation")

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "urllib3", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    cfg = load_config(a.config)
    db = DB(cfg.path("data_dir") / "clipper.db")

    if a.cmd == "clip":
        ids = pipeline.process(cfg, db, a.target, a.creator, a.force)
        if ids and cfg["schedule"].get("require_approval", True):
            print("\n👉 Vérifie les clips : python -m clipper review")
    elif a.cmd == "watch":
        pipeline.watch_once(cfg, db)
    elif a.cmd == "run":
        every = int(cfg["watch"]["check_every_minutes"]) * 60
        last_watch = 0.0
        log.info("Mode automatique lancé (Ctrl+C pour arrêter). Publication : %s", cfg["publish"]["mode"])
        while True:
            if time.time() - last_watch >= every:
                pipeline.watch_once(cfg, db)
                last_watch = time.time()
            pipeline.publish_due(cfg, db)
            if a.once:
                break
            time.sleep(60)
    elif a.cmd == "review":
        out = pipeline.review_html(cfg, db, cfg.path("output_dir") / "revue.html")
        print(f"Page de revue : {out}")
        webbrowser.open(out.as_uri())
    elif a.cmd == "approve":
        if not a.ids and not a.all:
            ap.error("donne des IDs ou --all")
        n = pipeline.approve(db, None if a.all else a.ids)
        print(f"✅ {n} clip(s) validé(s) et planifié(s)")
    elif a.cmd == "reject":
        done = pipeline.reject(db, a.ids)
        pipeline.reschedule(cfg, db)
        extra = sorted(set(done) - set(a.ids))
        print(f"Rejeté(s) : {done}" + (f" (dont {extra} : parties suivantes de la même série)" if extra else "")
              + ". Horaires recalculés.")
    elif a.cmd == "reschedule":
        pipeline.reschedule(cfg, db)
        print("Horaires recalculés.")
    elif a.cmd == "queue":
        rows = db.clips("status NOT IN ('rejected')")
        if not rows:
            print("File vide.")
        for r in rows:
            part = f"P{r['part']}/{r['total']}" if r["total"] > 1 else "    "
            print(f"#{r['id']:<4} {r['status']:<8} {schedule.fmt_local(cfg, r['scheduled_at']):<16} {part}  "
                  f"{(r['creator'] or '')[:18]:<18} {r['hook'][:40] if r['hook'] else ''}"
                  + (f"  ⚠ {r['error'][:60]}" if r["error"] else ""))
    elif a.cmd == "publish":
        if cfg["publish"]["mode"] != "tiktok":
            print("Mode publication = manual : les clips sont dans output/ avec legendes.txt.\n"
                  "Mets publish.mode: tiktok dans config.yaml pour publier automatiquement.")
            return 0
        n = pipeline.publish_due(cfg, db, a.id, max_posts=1 if not a.id else 1)
        print(f"{n} clip(s) publié(s)")
    elif a.cmd == "tiktok-auth":
        from .tiktok import TikTok
        tt = TikTok(cfg.path("data_dir"))
        url, _ = tt.auth_url()
        print("1) Ouvre ce lien, connecte-toi et autorise l'appli :\n\n" + url + "\n")
        webbrowser.open(url)
        red = input("2) Colle ici l'URL complète vers laquelle tu as été redirigé : ")
        tt.exchange(red)
        info = tt.creator_info()
        print(f"✅ Connecté : @{info.get('creator_username')} — confidentialités autorisées : "
              f"{info.get('privacy_level_options')}")
    elif a.cmd == "doctor":
        ok_all = True
        for name, ok, msg in pipeline.doctor(cfg):
            ok_all &= ok or name.startswith("Clé")
            print(f"{'✅' if ok else '❌'} {name:<32} {msg}")
        return 0 if ok_all else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
