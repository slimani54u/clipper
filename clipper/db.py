"""Etat persistant (SQLite) : vidéos traitées, clips, file de publication."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    creator TEXT,
    title TEXT,
    url TEXT,
    status TEXT,              -- processing | done | skipped | error
    info TEXT,
    error TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT,
    creator TEXT,
    path TEXT,
    start REAL,
    end REAL,
    score REAL,
    series_id TEXT,
    part INTEGER,
    total INTEGER,
    hook TEXT,
    caption TEXT,
    status TEXT,              -- review | queued | posting | posted | rejected | error
    scheduled_at TEXT,
    publish_id TEXT,
    posted_at TEXT,
    error TEXT,
    created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # --- vidéos -------------------------------------------------------
    def video(self, vid: str):
        return self.conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()

    def upsert_video(self, vid: str, **fields) -> None:
        fields["updated_at"] = now_iso()
        if "info" in fields and not isinstance(fields["info"], str):
            fields["info"] = json.dumps(fields["info"], ensure_ascii=False)
        if self.video(vid) is None:
            fields.setdefault("created_at", now_iso())
            cols = ["id", *fields]
            self.conn.execute(
                f"INSERT INTO videos ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                (vid, *fields.values()),
            )
        else:
            sets = ",".join(f"{k}=?" for k in fields)
            self.conn.execute(f"UPDATE videos SET {sets} WHERE id=?", (*fields.values(), vid))
        self.conn.commit()

    # --- clips --------------------------------------------------------
    def add_clip(self, **fields) -> int:
        fields.setdefault("created_at", now_iso())
        cols = list(fields)
        cur = self.conn.execute(
            f"INSERT INTO clips ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            tuple(fields.values()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_clip(self, cid: int, **fields) -> None:
        sets = ",".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE clips SET {sets} WHERE id=?", (*fields.values(), cid))
        self.conn.commit()

    def clips(self, where: str = "1=1", params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(
            f"SELECT * FROM clips WHERE {where} ORDER BY scheduled_at IS NULL, scheduled_at, id",
            params,
        ).fetchall()

    def last_scheduled(self) -> str | None:
        row = self.conn.execute(
            "SELECT MAX(scheduled_at) m FROM clips WHERE status IN ('review','queued','posting','posted')"
        ).fetchone()
        return row["m"] if row else None
