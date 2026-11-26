"""Montage vertical 9:16 : recadrage qui suit le visage (ou fond flou),
sous-titres animés mot par mot, accroche, étiquette Partie x/N, carte "la suite"."""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from .selection import Clip

log = logging.getLogger("clipper")
ASSETS = Path(__file__).resolve().parent.parent / "assets"


# --------------------------------------------------------------------- utilitaires
def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    d = json.loads(out.stdout)
    st = d["streams"][0]
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    has_audio = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    ).stdout.strip() != ""
    return {"w": int(st["width"]), "h": int(st["height"]), "fps": float(num) / float(den or 1),
            "duration": float(d["format"]["duration"]), "audio": has_audio}


def ass_color(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_escape(s: str) -> str:
    return s.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


# --------------------------------------------------------------------- suivi du visage
def face_track(src: Path, start: float, end: float, info: dict, sample_fps: float = 3.0) -> tuple[list[tuple[float, float]], float]:
    """Renvoie [(t_relatif, centre_x_normalisé)] « caméra stable » + taux de détection."""
    import cv2

    cascade_path = ASSETS / "haarcascade_frontalface_default.xml"
    if not cascade_path.exists():
        return [(0.0, 0.5)], 0.0
    cascade = cv2.CascadeClassifier(str(cascade_path))
    cap = cv2.VideoCapture(str(src))
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    step = max(1, int(round(info["fps"] / sample_fps)))
    samples: list[tuple[float, float | None, object]] = []
    frame_i = 0
    t = start
    while t < end:
        ok = cap.grab()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 or (start + frame_i / info["fps"])
        if frame_i % step == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            small = cv2.resize(frame, (480, int(480 * frame.shape[0] / frame.shape[1])))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            gray = cv2.equalizeHist(gray)
            faces = cascade.detectMultiScale(gray, 1.15, 5, minSize=(28, 28))
            hist = cv2.calcHist([small], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
            cv2.normalize(hist, hist)
            cx = None
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                cx = (x + w / 2) / small.shape[1]
            samples.append((t - start, cx, hist))
        frame_i += 1
    cap.release()
    if not samples:
        return [(0.0, 0.5)], 0.0

    rate = sum(1 for _, cx, _ in samples if cx is not None) / len(samples)
    # caméra « stable » : ne bouge que si le visage s'éloigne nettement, ou à un changement de plan
    keys: list[tuple[float, float]] = []
    cam = next((cx for _, cx, _ in samples if cx is not None), 0.5)
    keys.append((0.0, cam))
    pending = 0
    prev_hist = samples[0][2]
    for rel, cx, hist in samples[1:]:
        cut = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL) < 0.55
        prev_hist = hist
        if cx is None:
            continue
        if cut and abs(cx - cam) > 0.04:
            cam = cx
            keys.append((rel, cam))
            pending = 0
        elif abs(cx - cam) > 0.12:
            pending += 1
            if pending >= 2:                       # confirmé sur 2 échantillons
                cam = cx
                keys.append((rel, cam))
                pending = 0
        else:
            pending = 0
    return keys, rate


def crop_x_expr(keys: list[tuple[float, float]], src_w: int, crop_w: int) -> str:
    def px(cx: float) -> int:
        return int(min(max(cx * src_w - crop_w / 2, 0), src_w - crop_w))

    expr = str(px(keys[-1][1]))
    for (t_next, _), (_, cx) in zip(reversed(keys[1:]), reversed(keys[:-1])):
        expr = f"if(lt(t,{t_next:.2f}),{px(cx)},{expr})"
    return expr


# --------------------------------------------------------------------- sous-titres
def build_ass(clip: Clip, words: list[dict], cfg: dict, layout: str, out: Path) -> None:
    rc = cfg["render"]
    W, H = rc["width"], rc["height"]
    fs = rc["font_size"]
    font = rc["font"]
    hl = ass_color(rc["highlight_color"])
    upper = rc.get("uppercase", True)
    sub_y = int(H * (1 - rc["subtitle_position"]))         # MarginV depuis le bas
    if layout == "blur":
        sub_y = int(H * 0.27)

    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,{font},{fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,7,3,2,70,70,{sub_y},1",
        f"Style: Hook,{font},{int(fs * 0.82)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H28000000,-1,0,0,0,100,100,1,0,3,18,0,8,80,80,{int(H * 0.15)},1",
        f"Style: Part,{font},{int(fs * 0.55)},&H00000000,&H00000000,{hl},{hl},-1,0,0,0,100,100,2,0,3,12,0,8,80,80,{int(H * 0.075)},1",
        f"Style: Next,{font},{int(fs * 0.8)},&H00000000,&H00000000,{hl},{hl},-1,0,0,0,100,100,1,0,3,20,0,5,80,80,0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    dur = clip.duration

    def ev(layer: int, a: float, b: float, style: str, text: str) -> None:
        lines.append(f"Dialogue: {layer},{ass_time(a)},{ass_time(b)},{style},,0,0,0,,{text}")

    # mots relatifs au clip
    rel = [{"w": w["w"], "s": w["s"] - clip.start, "e": w["e"] - clip.start}
           for w in words if w["e"] > clip.start and w["s"] < clip.end]
    # groupes de mots
    n = max(1, int(rc["words_per_caption"]))
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(rel):
        cur.append(w)
        nxt = rel[i + 1] if i + 1 < len(rel) else None
        chars = sum(len(x["w"]) + 1 for x in cur)
        brk = (len(cur) >= n or chars > 18 or w["w"].endswith((".", "!", "?", ",", "…"))
               or (nxt and nxt["s"] - w["e"] > 0.45) or nxt is None)
        if brk:
            chunks.append(cur)
            cur = []
    for ci, ch in enumerate(chunks):
        nxt_start = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else dur
        ch_end = min(nxt_start, ch[-1]["e"] + 0.35)
        for wi, w in enumerate(ch):
            a = max(0.0, w["s"])
            b = ch[wi + 1]["s"] if wi + 1 < len(ch) else ch_end
            if b <= a:
                continue
            parts = []
            for k, x in enumerate(ch):
                t = ass_escape(x["w"].upper() if upper else x["w"])
                if k == wi:
                    parts.append(f"{{\\c{hl}\\fscx112\\fscy112}}{t}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                else:
                    parts.append(t)
            ev(1, a, min(b, dur), "Sub", " ".join(parts))

    hook = (clip.hook or "").strip()
    if hook and (clip.part == 1 or rc.get("hook_on_every_part", True)):
        ev(2, 0, min(rc["hook_seconds"], dur), "Hook", "{\\fad(120,250)}" + ass_escape(hook.upper()))
    if rc.get("show_part_label", True) and clip.total > 1:
        ev(3, 0, dur, "Part", ass_escape(f"PARTIE {clip.part}/{clip.total}"))
    if clip.part < clip.total and rc.get("end_card_seconds", 0) > 0:
        a = max(0, dur - rc["end_card_seconds"])
        ev(4, a, dur, "Next", "{\\fad(150,0)}" + ass_escape(f"LA SUITE → PARTIE {clip.part + 1}"))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- rendu
def render_clip(src: Path, clip: Clip, words: list[dict], cfg: dict, out_mp4: Path) -> dict:
    rc = cfg["render"]
    W, H = rc["width"], rc["height"]
    info = probe(src)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    mode = rc["mode"]
    keys, rate = [(0.0, 0.5)], 0.0
    vertical_src = info["h"] >= info["w"]
    if vertical_src:
        layout = "fill"
    else:
        if mode in ("auto", "crop"):
            keys, rate = face_track(src, clip.start, clip.end, info)
        layout = "crop" if (mode == "crop" or (mode == "auto" and rate >= 0.4)) else "blur"

    if layout == "fill":
        vf = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v0]"
    elif layout == "crop":
        cw = int(info["h"] * W / H) // 2 * 2
        cw = min(cw, info["w"] // 2 * 2)
        vf = (f"[0:v]crop={cw}:ih:x='{crop_x_expr(keys, info['w'], cw)}':y=0,"
              f"scale={W}:{H}:flags=lanczos,setsar=1[v0]")
    else:
        vf = (f"[0:v]split[a][b];[a]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,"
              f"crop={W // 4}:{H // 4},gblur=sigma=12,eq=brightness=-0.12:saturation=1.15,"
              f"scale={W}:{H}[bg];[b]scale={W}:-2:flags=lanczos[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2-{int(H * 0.04)},setsar=1[v0]")

    ass = out_mp4.with_suffix(".ass")
    build_ass(clip, words, cfg, layout, ass)
    vf += f";[v0]ass={ass.name},fps={rc['fps']}[v]"

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{clip.start:.3f}", "-t", f"{clip.duration:.3f}", "-i", str(Path(src).resolve()),
           "-filter_complex", vf, "-map", "[v]"]
    if info["audio"]:
        cmd += ["-map", "0:a:0"]
        af = "loudnorm=I=-14:TP=-1.5:LRA=11" if rc.get("loudnorm", True) else "anull"
        cmd += ["-af", f"{af},afade=t=out:st={max(0, clip.duration - 0.25):.2f}:d=0.25",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += ["-c:v", "libx264", "-preset", rc["preset"], "-crf", str(rc["crf"]),
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-movflags", "+faststart", out_mp4.name]
    res = subprocess.run(cmd, cwd=out_mp4.parent, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg a échoué : {res.stderr.strip()[-800:]}")
    ass.unlink(missing_ok=True)
    thumb = out_mp4.with_suffix(".jpg")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{min(1.5, clip.duration / 2):.2f}",
                    "-i", out_mp4.name, "-frames:v", "1", "-vf", "scale=360:-2", thumb.name],
                   cwd=out_mp4.parent, capture_output=True)
    return {"layout": layout, "face_rate": round(rate, 2), "camera_moves": len(keys) - 1}
