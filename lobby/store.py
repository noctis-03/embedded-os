"""로비폰 로컬 저장소 (SQLite): 출입 기록과 사용한 토큰.

오프라인일 때도 '이 로비폰 기준 1회 사용'을 지키고,
연결이 돌아오면 이 기록을 단지 서버와 동기화한다 (다음 단계).
"""
import datetime as dt
import sqlite3

from pathlib import Path
from common import clock


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS access_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                kind TEXT NOT NULL,          -- parcel / visitor / unknown
                allowed INTEGER NOT NULL,    -- 1 허용, 0 거부
                reason TEXT NOT NULL,
                detail TEXT,
                synced INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS used_tokens (
                key TEXT PRIMARY KEY,
                ts TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_sync (
                key TEXT PRIMARY KEY,     -- 오프라인 동안 허용한 택배 QR
                ts TEXT NOT NULL
            );
        """)
        self.db.commit()

    @staticmethod
    def _now() -> str:
        return clock.now().isoformat(timespec="seconds")

    def is_used(self, key: str) -> bool:
        row = self.db.execute("SELECT 1 FROM used_tokens WHERE key = ?", (key,)).fetchone()
        return row is not None

    def mark_used(self, key: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO used_tokens (key, ts) VALUES (?, ?)",
                        (key, self._now()))
        self.db.commit()

    def log(self, kind: str, allowed: bool, reason: str, detail: str = "",
            synced: bool = False) -> int:
        cur = self.db.execute(
            "INSERT INTO access_log (ts, kind, allowed, reason, detail, synced) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (self._now(), kind, int(allowed), reason, detail, int(synced)))
        self.db.commit()
        return cur.lastrowid

    def unsynced_logs(self, limit: int = 50):
        return self.db.execute(
            "SELECT id, ts, kind, allowed, reason, detail FROM access_log "
            "WHERE synced = 0 ORDER BY id LIMIT ?", (limit,)).fetchall()

    def mark_logs_synced(self, ids) -> None:
        self.db.executemany("UPDATE access_log SET synced = 1 WHERE id = ?", [(i,) for i in ids])
        self.db.commit()

    def add_pending(self, key: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO pending_sync (key, ts) VALUES (?, ?)",
                        (key, self._now()))
        self.db.commit()

    def pending(self):
        return [{"key": k, "ts": ts} for k, ts in
                self.db.execute("SELECT key, ts FROM pending_sync ORDER BY ts").fetchall()]

    def clear_pending(self, keys) -> None:
        self.db.executemany("DELETE FROM pending_sync WHERE key = ?", [(k,) for k in keys])
        self.db.commit()

    def recent(self, limit: int = 20):
        return self.db.execute(
            "SELECT ts, kind, allowed, reason, detail FROM access_log ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
