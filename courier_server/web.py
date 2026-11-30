"""택배사 서버 (포트 7000). 택배기사 단말이 배송지마다 서명된 택배 QR을 받아 간다.

    python3 -m courier_server.web

개인키(courier_server/keys/CJ.pem)는 이 프로그램만 읽는다. 단지 서버·로비폰은 공개키만 쓴다.

API
  POST /api/issue        {"dong": "101", "ho": "1203", "window": "now2h" | "today" | "HH:MM-HH:MM"}
                         → {"token", "invoice", "dong", "ho", "date", "window", "company"}
  GET  /api/deliveries   오늘 발급한 배송 목록 (최근 순)
  GET  /api/health
"""
import datetime as dt
import logging
import random
import re
import threading

from flask import Flask, jsonify, request

from common.tokens import load_private_key, make_parcel_token
from courier_server.keygen import KEYS_DIR, ensure

COMPANY = "CJ"
PORT = 7000
WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")


def delivery_window(choice: str, now: dt.datetime) -> str:
    if choice == "today":
        return "00:00-23:59"
    if WINDOW_RE.match(choice or ""):
        return choice
    end = min(now + dt.timedelta(hours=2), now.replace(hour=23, minute=59))
    return f"{now:%H:%M}-{end:%H:%M}"                # 기본: 지금부터 2시간


def create_app() -> Flask:
    ensure(COMPANY)
    key = load_private_key(KEYS_DIR / f"{COMPANY}.pem")
    deliveries: list[dict] = []
    lock = threading.Lock()
    app = Flask(__name__)

    @app.post("/api/issue")
    def issue():
        data = request.get_json(silent=True) or {}
        dong, ho = str(data.get("dong", "")).strip(), str(data.get("ho", "")).strip()
        if not (dong.isdigit() and ho.isdigit() and len(dong) <= 4 and len(ho) <= 5):
            return jsonify(error="동·호를 숫자로 입력하세요"), 400
        now = dt.datetime.now()
        window = delivery_window(str(data.get("window", "")), now)
        invoice = "".join(random.choices("0123456789", k=10))
        date = now.date().isoformat()
        token = make_parcel_token(key, COMPANY, dong, ho, date, window, invoice)
        item = {"token": token, "invoice": invoice, "dong": dong, "ho": ho, "date": date,
                "window": window, "company": COMPANY, "issued": now.strftime("%H:%M:%S")}
        with lock:
            deliveries.insert(0, item)
            del deliveries[50:]
        return jsonify(item)

    @app.get("/api/deliveries")
    def list_deliveries():
        with lock:
            return jsonify(items=list(deliveries))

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
