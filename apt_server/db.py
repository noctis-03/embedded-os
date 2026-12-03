"""단지 서버 DB (SQLite). 요청마다 새 연결을 열어 스레드 문제를 피한다."""
import datetime as dt
import sqlite3

from contextlib import contextmanager
from pathlib import Path
from common import clock

DB_PATH = Path(__file__).resolve().parent / "data" / "apt.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS invites (
    id TEXT PRIMARY KEY,
    dong TEXT NOT NULL,
    ho TEXT NOT NULL,
    start TEXT NOT NULL,          -- 방문 가능 시작 (YYYY-MM-DDTHH:MM)
    end TEXT NOT NULL,            -- 방문 가능 끝
    created TEXT NOT NULL,
    device_pub TEXT,              -- 처음 연 기기의 공개키 (base64 SPKI)
    device_bound_at TEXT,
    used_at TEXT,
    used_by TEXT,
    guest TEXT,                   -- 방문자 이름 (입주민이 고른 방문자 폰, 예: 방문자 폰 1)
    for_device TEXT,
    left_at TEXT,                 -- 방문자가 '나가기'를 누른 시각 (방문 끝)              -- 입주민이 고른 방문자 폰의 기기 ID (이 폰에서만 열 수 있음)
    revoked INTEGER NOT NULL DEFAULT 0   -- 입주민이 취소함
);
CREATE TABLE IF NOT EXISTS parcels (
    key TEXT PRIMARY KEY,         -- 택배사:운송장번호
    used_at TEXT,
    used_by TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    reuse_count INTEGER NOT NULL DEFAULT 0   -- 이미 쓴 QR을 다시 찍은 횟수 (캡처본 시도)
);
CREATE TABLE IF NOT EXISTS home_events (    -- 세대 모듈(현관 한정 실내 배송)의 판정 사건
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    dong TEXT NOT NULL,
    ho TEXT NOT NULL,
    kind TEXT NOT NULL,           -- unlock · placed · dwell · violation · door_left_open · done · left · rejected · ...
    level TEXT NOT NULL,          -- ok · info · warn · no
    text TEXT NOT NULL,
    company TEXT,
    invoice TEXT
);
CREATE TABLE IF NOT EXISTS home_settings (  -- 세대별 실내 배송 동의
    dong TEXT NOT NULL,
    ho TEXT NOT NULL,
    inner_delivery INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (dong, ho)
);
CREATE TABLE IF NOT EXISTS access_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    lobby TEXT NOT NULL,
    kind TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    reason TEXT NOT NULL,
    detail TEXT
);
"""


def now_text() -> str:
    return clock.now().isoformat(timespec="seconds")


def connect(path=None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """예전 DB 파일에 새 칸 추가 (DB를 지우지 않아도 되게)."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(invites)")}
    if "guest" not in columns:
        conn.execute("ALTER TABLE invites ADD COLUMN guest TEXT")
    if "revoked" not in columns:
        conn.execute("ALTER TABLE invites ADD COLUMN revoked INTEGER NOT NULL DEFAULT 0")
    if "for_device" not in columns:
        conn.execute("ALTER TABLE invites ADD COLUMN for_device TEXT")
    if "left_at" not in columns:
        conn.execute("ALTER TABLE invites ADD COLUMN left_at TEXT")
    parcel_columns = {row["name"] for row in conn.execute("PRAGMA table_info(parcels)")}
    if "reuse_count" not in parcel_columns:
        conn.execute("ALTER TABLE parcels ADD COLUMN reuse_count INTEGER NOT NULL DEFAULT 0")
    conn.commit()


@contextmanager
def session(path=None):
    """with session() as conn: ... — 끝나면 커밋하고 연결을 닫는다."""
    conn = connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()
