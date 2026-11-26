"""Tests hors-ligne : IA simulée, découpe en parties, recadrage visage, file de publication, API TikTok simulée."""
import json, os, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clipper.config import load_config
from clipper import transcribe, selection, render, schedule

TD = Path(os.environ.get("TESTDATA", "testdata"))
cfg = load_config(TD / "proj" / "config.yaml")
words = json.loads((TD / "words.json").read_text())
heat = json.loads((TD / "interview.heatmap.json").read_text())
sents = transcribe.sentences(words)
print(f"{len(sents)} phrases")
for s in sents[:3]: print("  ", s["i"], round(s["s"],1), s["text"])

# --- IA simulée : une longue histoire (doit être découpée en parties) + un moment court
def idx(word):
    return next(s["i"] for s in sents if word in s["text"])
story_a, story_b = idx("Le jour où"), idx("Au Brésil")
offer_a, offer_b = idx("un truc incroyable"), idx("Merci")
cfg["selection"]["max_clip_seconds"] = 50
fake = {"moments": [
    {"start": offer_a, "end": offer_b, "score": 92, "hook": "IL VOULAIT ACHETER MA CHAÎNE", "title": "50 000€ pour ma chaîne… j'ai dit non", "hashtags": ["#youtube", "#business"], "why": "chiffre choc"},
    {"start": story_a, "end": story_b, "score": 85, "hook": "MON CLIENT A FUI AU BRÉSIL", "title": "Il est parti avec mon argent", "hashtags": ["#arnaque"], "why": "histoire"},
    {"start": idx("combien ça coûte"), "end": idx("Sans pub"), "score": 70, "hook": "LES VRAIS CHIFFRES", "title": "Combien coûte une chaîne en 2026", "hashtags": ["#youtube"], "why": "chiffres"},
]}
class FakeMsgs:
    def create(self, **kw):
        assert "Transcription" in kw["messages"][0]["content"]
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="Voici:\n" + json.dumps(fake))])
fake_mod = types.SimpleNamespace(Anthropic=lambda: types.SimpleNamespace(messages=FakeMsgs()))
sys.modules["anthropic"] = fake_mod
os.environ["ANTHROPIC_API_KEY"] = "test"
cfg["selection"]["max_story_seconds"] = 140
clips = selection.select_clips(words, sents, heat, cfg, "vid", 240, "Titre", "Créateur")
for c in clips:
    print(f"  {c.series_id} P{c.part}/{c.total} {c.start:6.1f}-{c.end:6.1f} ({c.duration:4.1f}s) score={c.score:.2f} hook={c.hook!r}")
    print("     début:", c.text[:70], "| fin:", c.text[-50:])
assert any(c.total > 1 for c in clips), "la longue histoire aurait dû être découpée"
assert all(c.duration <= cfg["selection"]["max_clip_seconds"] + 1 for c in clips)
for c in clips:   # aucune coupe au milieu d'un mot
    assert any(abs(c.start - (w["s"] - 0.15)) < 0.01 or c.start == 0 for w in words)

# --- recadrage visage simulé (la caméra se déplace 2 fois)
render.face_track = lambda *a, **k: ([(0.0, 0.3), (12.0, 0.7), (30.0, 0.5)], 0.9)
cfg["render"]["mode"] = "auto"
c = clips[0]
c.end = c.start + 35
out = TD / "proj" / "output" / "test_crop.mp4"
meta = render.render_clip(TD / "interview.mp4", c, words, cfg, out)
print("rendu crop:", meta, out.stat().st_size // 1024, "Ko")
assert meta["layout"] == "crop" and meta["camera_moves"] == 2

# --- planning
recs = [{"series_id": c.series_id, "part": c.part, "score": c.score, "id": i} for i, c in enumerate(clips)]
for r in schedule.assign(cfg, recs, None):
    print("  ", schedule.fmt_local(cfg, r["scheduled_at"]), r["series_id"], "P", r["part"])
print("OK")
