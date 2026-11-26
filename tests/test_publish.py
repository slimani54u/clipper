"""Teste la file de validation + publication avec une API TikTok simulée."""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests
from clipper.config import load_config
from clipper.db import DB
from clipper import pipeline

TD = Path(os.environ.get("TESTDATA", "testdata"))
cfg = load_config(TD / "proj" / "config.yaml")
cfg["publish"]["mode"] = "tiktok"
db = DB(cfg.path("data_dir") / "clipper.db")
os.environ.update(TIKTOK_CLIENT_KEY="k", TIKTOK_CLIENT_SECRET="s", TIKTOK_REDIRECT_URI="https://x.y/cb")
(cfg.path("data_dir") / "tiktok_token.json").write_text(json.dumps(
    {"access_token": "AT", "refresh_token": "RT", "expires_in": 86400, "obtained_at": int(time.time())}))

calls = []
class R:
    def __init__(self, code, d): self.status_code, self._d, self.content, self.text = code, d, b"x", json.dumps(d)
    def json(self): return self._d
def fake_post(url, json=None, data=None, headers=None, timeout=None):
    calls.append(("POST", url.split("/v2")[1], json))
    if "creator_info" in url:
        return R(200, {"data": {"creator_username": "moi", "privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}})
    if "video/init" in url:
        return R(200, {"data": {"publish_id": "p_123", "upload_url": "https://upload.example/u"}, "error": {"code": "ok"}})
    if "status/fetch" in url:
        return R(200, {"data": {"status": "PUBLISH_COMPLETE"}, "error": {"code": "ok"}})
    raise AssertionError(url)
def fake_put(url, data=None, headers=None, timeout=None):
    calls.append(("PUT", headers["Content-Range"], len(data))); return R(201, {})
requests.post, requests.put = fake_post, fake_put

rows = db.clips("status='review'")
print("à valider :", [r["id"] for r in rows])
# rien ne doit partir tant que ce n'est pas validé
assert pipeline.publish_due(cfg, db) == 0
pipeline.approve(db, None)
# la partie 2 ne doit pas partir avant la partie 1 : on force les horaires dans le passé, partie 2 d'abord
p = [dict(r) for r in db.clips("status='queued'")]
for r in p:
    db.update_clip(r["id"], scheduled_at="2000-01-01T00:00:%02d+00:00" % (10 - r["part"]))
n = pipeline.publish_due(cfg, db, max_posts=5)
st = {r["id"]: (r["part"], r["status"]) for r in db.clips("1=1")}
print("publiés :", n, st)
order = [r["part"] for r in db.clips("status='posted'")]
init = [c for c in calls if c[1] == "/post/publish/video/init/"]
print("1er init :", json.dumps(init[0][2]["post_info"], ensure_ascii=False)[:300])
assert init[0][2]["post_info"]["privacy_level"] == "SELF_ONLY"
puts = [c for c in calls if c[0] == "PUT"]
print("uploads :", puts)
size = Path(db.clips("1=1")[0]["path"]).stat().st_size
print("OK")
