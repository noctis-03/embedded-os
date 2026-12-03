"""택배사 배송 일정 (SQLite).

쇼핑몰에서 주문이 들어오면 배송 일정이 생긴다. 입주민은 배송일만 고르고,
시간창은 택배사가 정한다 (계획서: 택배사가 '배송 예정 정보'로 QR을 발급).

window는 '배송 예정 시간'(입주민 안내)이다. 출입 규칙이 아니어서 QR에 넣지 않는다.
QR은 기사가 들어가기 직전에 받고, 받은 순간부터 N분만 유효하다 (common/tokens.py).

상태: scheduled(배송 예정) → issued(기사에게 QR 발급) / cancelled(취소)
      공동현관 통과 여부는 단지 서버가 안다 (택배 QR 사용 기록).
"""
import datetime as dt
import random
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "courier.db"

# 하루를 시간창으로 나눈다 (00~06시는 새벽 배송)
WINDOWS = ["00:00-06:00", "06:00-09:00", "09:00-12:00", "12:00-15:00", "15:00-18:00", "18:00-21:00",
           "21:00-23:59"]
DAYTIME = WINDOWS[2:6]                    # 다른 날 배송은 낮 시간창에 고르게 나눈다

SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries (
    invoice TEXT PRIMARY KEY,       -- 운송장번호
    company TEXT NOT NULL,
    shop TEXT NOT NULL,             -- 주문한 쇼핑몰
    item TEXT NOT NULL,
    dong TEXT NOT NULL,
    ho TEXT NOT NULL,
    date TEXT NOT NULL,             -- 배송일 YYYY-MM-DD
    window TEXT NOT NULL,           -- 시간창 HH:MM-HH:MM (택배사가 정함)
    status TEXT NOT NULL DEFAULT 'scheduled',
    created TEXT NOT NULL,
    issued_at TEXT,
    cancelled_at TEXT
);
CREATE TABLE IF NOT EXISTS qr_issues (      -- QR 발급 기록 (누가 · 언제). 운송장당 하루 발급 횟수 제한에도 쓴다
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice TEXT NOT NULL,
    ts TEXT NOT NULL,
    who TEXT
);
"""


@contextmanager
def session(path=None):
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.executescript(SCHEMA)
            yield conn
    finally:
        conn.close()


def _window_of(time_text: str) -> str | None:
    # 칸의 끝 시각은 다음 칸의 시작이다 (09:00은 06:00-09:00이 아니라 09:00-12:00 칸). 마지막 칸만 23:59까지 포함
    for window in WINDOWS:
        start, end = window.split("-")
        if start <= time_text < end or (window == WINDOWS[-1] and time_text == end):
            return window
    return None


TODAY_MINUTES = 60                        # 오늘 배송: 주문한 시각부터 1시간 (시연에서 QR이 곧 만료되지 않게)


def assign_window(conn, date: str, now: dt.datetime) -> str:
    """배송일이 오늘이면 지금부터 1시간(바로 배송 출발), 다른 날이면 가장 한가한 낮 시간창."""
    if date == now.date().isoformat():
        start = now.replace(second=0, microsecond=0)
        end = min(start + dt.timedelta(minutes=TODAY_MINUTES), start.replace(hour=23, minute=59))
        return f"{start:%H:%M}-{end:%H:%M}"
    counts = {w: 0 for w in WINDOWS}
    for row in conn.execute("SELECT window, COUNT(*) AS n FROM deliveries "
                            "WHERE date = ? AND status != 'cancelled' GROUP BY window", (date,)):
        if row["window"] in counts:
            counts[row["window"]] = row["n"]
    return min(DAYTIME, key=lambda w: (counts[w], DAYTIME.index(w)))


def new_invoice(conn) -> str:
    while True:
        invoice = "".join(random.choices("0123456789", k=10))
        if not conn.execute("SELECT 1 FROM deliveries WHERE invoice = ?", (invoice,)).fetchone():
            return invoice


def create(conn, *, company: str, shop: str, item: str, dong: str, ho: str, date: str,
           now: dt.datetime, window: str | None = None, status: str = "scheduled") -> dict:
    invoice = new_invoice(conn)
    window = window or assign_window(conn, date, now)
    conn.execute("INSERT INTO deliveries (invoice, company, shop, item, dong, ho, date, window, "
                 "status, created, issued_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (invoice, company, shop, item, dong, ho, date, window, status,
                  now.isoformat(timespec="seconds"),
                  now.isoformat(timespec="seconds") if status == "issued" else None))
    return get(conn, invoice)


def get(conn, invoice: str) -> dict | None:
    row = conn.execute("SELECT * FROM deliveries WHERE invoice = ?", (invoice,)).fetchone()
    return dict(row) if row else None


def listing(conn, date: str | None = None, dong: str | None = None, ho: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM deliveries WHERE 1=1", []
    if date:
        sql += " AND date = ?"
        args.append(date)
    if dong:
        sql += " AND dong = ?"
        args.append(dong)
    if ho:
        sql += " AND ho = ?"
        args.append(ho)
    sql += " ORDER BY date, window, dong, ho, created"
    # slot: 일정표에서 묶어 보여 줄 시간 칸 (오늘 배송 '11:50-12:50'은 시작 시각이 든 '09:00-12:00' 칸에)
    return [{**dict(row), "slot": _window_of(row["window"].split("-")[0]) or row["window"]}
            for row in conn.execute(sql, args)]
