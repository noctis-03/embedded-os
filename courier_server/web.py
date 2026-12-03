"""택배사 서버 (포트 7000). 쇼핑몰 주문을 받아 배송 일정을 만들고, 기사에게 서명된 택배 QR을 준다.

    python3 -m courier_server.web

개인키(courier_server/keys/CJ.pem)는 이 프로그램만 읽는다. 단지 서버·로비폰은 공개키만 쓴다.

API
  POST /api/orders                  쇼핑몰 → 배송 요청 {"shop","item","dong","ho","date"} (시간창은 택배사가 정함)
  GET  /api/schedule?date=&dong=&ho= 배송 일정
  POST /api/deliveries/<운송장>/qr    그 배송의 서명된 QR 발급 (기사 단말). 받은 순간부터 QR_VALID_MINUTES 동안 유효
                                     조건: 취소 안 됨 · 배송일이 오늘 · 하루 MAX_QR_ISSUES번까지 (배송 예정 시간은 안 봄)
  POST /api/deliveries/<운송장>/cancel 배송 취소 (주문 취소)
  POST /api/issue                   일정 없이 직접 QR 발급 {"dong","ho","window": "now2h"|"today"|"HH:MM-HH:MM"}
  GET  /api/deliveries              오늘 QR을 발급한 배송 (QR 문자열은 없음, 발급 횟수 포함)
  POST /api/reset                   시연용 전체 초기화 (Pi 안에서만)
  GET  /api/health
"""
import datetime as dt
import logging
import os
import re

from flask import Flask, jsonify, request

from common import clock
from common.tokens import load_private_key, make_parcel_token
from courier_server import schedule
from courier_server.keygen import KEYS_DIR, ensure

COMPANY = "CJ"
PORT = 7000
WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
MAX_DAYS_AHEAD = 7
# 짧은 QR: 기사가 그 동에 들어가기 직전에 받는다. 유효시간 = 받은 순간 ~ 이 시간 뒤 (배송 예정 시간과 무관).
# 실제 운영 권장 5분, 시연은 설명할 시간을 두고 10분. 환경변수 QR_VALID_MINUTES로 바꿀 수 있다 (만료 시연: 1).
QR_VALID_MINUTES = float(os.environ.get("QR_VALID_MINUTES", "10"))
MAX_QR_ISSUES = 5           # 운송장당 하루 발급 횟수 (QR 유출 확산 방지). 넘으면 택배사 문의


def delivery_window(choice: str, now: dt.datetime) -> str:
    """직접 발급(테스트용)의 배송 예정 시간 (안내용, QR에는 안 들어감)."""
    if choice == "today":
        return "00:00-23:59"
    if WINDOW_RE.match(choice or ""):
        return choice
    end = min(now + dt.timedelta(hours=2), now.replace(hour=23, minute=59))
    return f"{now:%H:%M}-{end:%H:%M}"                # 기본: 지금부터 2시간


def valid_unit(dong: str, ho: str) -> bool:
    return dong.isdigit() and ho.isdigit() and len(dong) <= 4 and len(ho) <= 5


def create_app(db_path=None) -> Flask:
    ensure(COMPANY)
    key = load_private_key(KEYS_DIR / f"{COMPANY}.pem")
    app = Flask(__name__)
    db = lambda: schedule.session(db_path)

    def sign(conn, d: dict) -> dict:
        """QR 발급: 받은 순간부터 QR_VALID_MINUTES. 발급 기록을 남긴다.
        valid_seconds는 서버 시계 기준 남은 시간 (기사 폰 시계와 무관하게 카운트다운)."""
        now = clock.now().replace(microsecond=0)
        expires = now + dt.timedelta(minutes=QR_VALID_MINUTES)
        token = make_parcel_token(key, d["company"], d["dong"], d["ho"], d["invoice"], not_before=now, expires=expires)
        conn.execute("INSERT INTO qr_issues (invoice, ts, who) VALUES (?, ?, ?)",
                     (d["invoice"], now.isoformat(), request.headers.get("X-Device", "")))
        return {"token": token, "not_before": now.isoformat(), "expires": expires.isoformat(),
                "valid_seconds": int((expires - now).total_seconds()),
                "issues_left": MAX_QR_ISSUES - issues_today(conn, d["invoice"])}

    def issues_today(conn, invoice: str) -> int:
        return conn.execute("SELECT COUNT(*) FROM qr_issues WHERE invoice = ? AND ts LIKE ?",
                            (invoice, clock.today().isoformat() + "%")).fetchone()[0]

    @app.post("/api/orders")
    def order():
        data = request.get_json(silent=True) or {}
        dong, ho = str(data.get("dong", "")).strip(), str(data.get("ho", "")).strip()
        item = str(data.get("item", "")).strip()[:40]
        if not valid_unit(dong, ho) or not item:
            return jsonify(error="주문 정보가 올바르지 않아요"), 400
        now = clock.now()
        try:
            date = dt.date.fromisoformat(str(data.get("date", "")))
        except ValueError:
            return jsonify(error="배송일 형식 오류"), 400
        if not (now.date() <= date <= now.date() + dt.timedelta(days=MAX_DAYS_AHEAD)):
            return jsonify(error=f"배송일은 오늘부터 {MAX_DAYS_AHEAD}일 안에서 골라 주세요"), 400
        with db() as conn:
            item_row = schedule.create(conn, company=COMPANY, shop=str(data.get("shop", "쇼핑몰"))[:20],
                                       item=item, dong=dong, ho=ho, date=date.isoformat(), now=now)
        return jsonify(item_row)

    @app.get("/api/schedule")
    def get_schedule():
        args = request.args
        with db() as conn:
            items = schedule.listing(conn, args.get("date") or None, args.get("dong") or None,
                                     args.get("ho") or None)
        return jsonify(items=items, windows=schedule.WINDOWS)

    @app.post("/api/deliveries/<invoice>/qr")
    def delivery_qr(invoice):
        with db() as conn:
            d = schedule.get(conn, invoice)
            if d is None:
                return jsonify(error="없는 배송이에요"), 404
            # 발급 조건: 취소 안 됨 · 배송일이 오늘 · 하루 발급 횟수 안. 배송 예정 시간은 보지 않는다 (늦어도 받을 수 있게)
            if d["status"] == "cancelled":
                return jsonify(error="취소된 배송이에요"), 409
            if d["date"] != clock.today().isoformat():
                return jsonify(error=f"배송일({d['date'][5:].replace('-', '/')})에만 QR을 받을 수 있어요"), 409
            if issues_today(conn, invoice) >= MAX_QR_ISSUES:
                return jsonify(error=f"QR은 하루 {MAX_QR_ISSUES}번까지 받을 수 있어요. 택배사에 문의해 주세요"), 429
            if d["status"] != "issued":
                conn.execute("UPDATE deliveries SET status = 'issued', issued_at = ? WHERE invoice = ?",
                             (clock.now().isoformat(timespec="seconds"), invoice))
                d = schedule.get(conn, invoice)
            return jsonify({**d, **sign(conn, d)})

    @app.post("/api/deliveries/<invoice>/cancel")
    def delivery_cancel(invoice):
        with db() as conn:
            d = schedule.get(conn, invoice)
            if d is None:
                return jsonify(error="없는 배송이에요"), 404
            if d["status"] != "cancelled":
                conn.execute("UPDATE deliveries SET status = 'cancelled', cancelled_at = ? WHERE invoice = ?",
                             (clock.now().isoformat(timespec="seconds"), invoice))
                d = schedule.get(conn, invoice)
        return jsonify(d)

    @app.post("/api/issue")
    def issue():
        data = request.get_json(silent=True) or {}
        dong, ho = str(data.get("dong", "")).strip(), str(data.get("ho", "")).strip()
        if not valid_unit(dong, ho):
            return jsonify(error="동·호를 숫자로 입력하세요"), 400
        now = clock.now()
        with db() as conn:
            d = schedule.create(conn, company=COMPANY, shop="직접 발급", item="택배", dong=dong, ho=ho,
                                date=now.date().isoformat(), now=now, status="issued",
                                window=delivery_window(str(data.get("window", "")), now))
            return jsonify({**d, **sign(conn, d), "issued": now.strftime("%H:%M:%S")})

    @app.get("/api/deliveries")
    def list_deliveries():
        today = clock.today().isoformat()
        with db() as conn:
            items = [d for d in schedule.listing(conn, today) if d["status"] == "issued"]
            items.sort(key=lambda d: d["issued_at"] or "", reverse=True)
            # QR 문자열은 주지 않는다 (목록을 볼 때마다 발급되면 안 되니까). QR은 /api/deliveries/<운송장>/qr로 받는다
            return jsonify(items=[{**d, "issued": (d["issued_at"] or "")[11:19],
                                   "issues": issues_today(conn, d["invoice"])} for d in items])

    @app.post("/api/reset")
    def reset():
        """시연용 전체 초기화: 배송 일정을 모두 지운다 (Pi 안에서만)."""
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(ok=False), 403
        with db() as conn:
            conn.execute("DELETE FROM deliveries")
            conn.execute("DELETE FROM qr_issues")
        return jsonify(ok=True)

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, company=COMPANY)

    return app


def main() -> None:
    import flask.cli
    flask.cli.show_server_banner = lambda *args, **kwargs: None
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"택배사 서버 시작: http://localhost:{PORT}")
    create_app().run(host="0.0.0.0", port=PORT, threaded=True)


if __name__ == "__main__":
    main()
