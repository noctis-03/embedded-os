"""세대 모듈 실행: 도어락 QR 확인 + 센서 판정 + 웹(:8200).

    python3 -m home.main              # 부품 없이 (테스트 패널로 센서 값 넣기)
    python3 -m home.main --gpio       # Pi: 레이더·리드 스위치·릴레이·부저·무게 매트 (config.HOME_IO = "gpio"일 때)

config.HOME_IO = "esp32"(기본)이면 세대 도어락 ESP32가 /api/io 로 붙는다 (esp32/doorlock/).

도어락 QR은 카메라 대신 /api/scan 으로도 받는다 (테스트 패널, 다른 카메라 프로그램).
택배 QR 확인은 로비와 같은 오프라인 서명 검증 + 호수 일치 + 도어락 단계 1회 소진.
"""
import argparse
import datetime as dt
import json
import logging
import sqlite3
import threading
import time

import requests
import urllib3
from flask import Flask, jsonify, request

from common import clock
from common.tokens import TokenError, check_parcel_rules, load_trusted_keys, parcel_key, parse_and_verify_parcel
from home import config
from home.judge import Delivery, Judge
from home.sensors import HardwareDevices, RemoteDevices, VirtualDevices

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
log = logging.getLogger("home")


def open_lobby_door() -> None:
    """방향 B: 세대 문 = 공동현관 모터 문. 로비폰에 열어 달라고 한다 (실패해도 판정은 계속)."""
    try:
        requests.post(config.LOBBY_DOOR_URL, json={"seconds": config.RELAY_OPEN_SECONDS}, timeout=1.5)
    except requests.RequestException as error:
        log.warning("공동현관 모터 문을 열지 못했어요: %s", error)


class Home:
    def __init__(self, devices, trusted_keys: dict, db_path=config.DB_PATH, apt_url=config.APT_URL):
        self.devices = devices
        self.keys = trusted_keys
        self.judge = Judge()
        self.apt_url = apt_url
        self.lock = threading.RLock()
        self.version = 0
        self.scans = []                       # 최근 도어락 스캔 결과
        self.consent_cache = True
        self.unit = (config.DONG, config.HO)  # 지금 현관의 세대: 도어락에 찍힌 택배 QR의 세대 (처음엔 기본 세대)
        db_path = str(db_path)
        if db_path != ":memory:":
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS used (key TEXT PRIMARY KEY, at TEXT)")

    # ---------- 단지 서버 ----------
    def _apt(self, method: str, path: str, **kwargs):
        try:
            res = requests.request(method, self.apt_url + path, timeout=1.5, verify=False, **kwargs)
            return res.json()
        except (requests.RequestException, ValueError):
            return None

    def report(self, ev: dict) -> None:
        """판정 사건을 단지 서버로 (입주민 알림 · 관리사무소 · 발표자 화면)."""
        body = {"dong": self.unit[0], "ho": self.unit[1], **{k: ev[k] for k in ("kind", "level", "text", "company", "invoice")},
                "ts": clock.now().isoformat(timespec="seconds")}
        threading.Thread(target=self._apt, args=("POST", "/api/home/event"), kwargs={"json": body}, daemon=True).start()

    def _record(self, events: list) -> None:
        for ev in events:
            self.report(ev)
        if events:
            self.version += 1

    # ---------- 도어락 ----------
    def scan(self, text: str) -> dict:
        """도어락에 QR. 결과 {ok, reason, ...}."""
        with self.lock:
            result = self._check(text.strip())
            result["at"] = clock.now().strftime("%H:%M:%S")
            self.scans.append(result)
            del self.scans[:-20]
            self.version += 1
            if not result["ok"]:
                self.report({"kind": "rejected", "level": "no", "text": f"도어락 거부 · {result['reason']}",
                             "company": result.get("company", ""), "invoice": result.get("invoice", "")})
            return result

    def _check(self, text: str) -> dict:
        if text.startswith("V1."):
            return {"ok": False, "reason": "방문자 QR은 공동현관에서만 써요"}
        try:
            payload = parse_and_verify_parcel(text, self.keys)
        except TokenError as error:
            return {"ok": False, "reason": error.reason}
        info = {"company": payload.get("c", ""), "invoice": payload.get("inv", "")}
        # 시연: 모형 현관은 '찍은 택배 QR의 세대' 현관이라고 본다 (호수를 정해 두지 않음)
        unit = (str(payload.get("d", "")), str(payload.get("h", "")))
        try:
            check_parcel_rules(payload, clock.now(), unit[0])
        except TokenError as error:
            return {**info, "ok": False, "reason": error.reason}
        key = "door:" + parcel_key(payload)
        if self.db.execute("SELECT 1 FROM used WHERE key = ?", (key,)).fetchone():
            return {**info, "ok": False, "reason": "도어락에서 이미 쓴 QR이에요"}
        server = self._apt("POST", "/api/home/verify", json={"dong": unit[0], "ho": unit[1],
                                                            "key": parcel_key(payload)})
        if server is not None:
            self.consent_cache = bool(server.get("consent"))
            if server.get("revoked"):
                return {**info, "ok": False, "reason": "취소된 주문의 QR이에요"}
        if not self.consent_cache:
            return {**info, "ok": False, "reason": "이 집은 현관 안 배송을 꺼 뒀어요 (문 앞에 두세요)"}
        snap = self.devices.read()
        if snap.inner_open:
            return {**info, "ok": False, "reason": "중문이 열려 있어요. 중문이 닫혀야 열려요"}
        # 위반이 난 배송도 기사가 나가고 문이 닫혔으면(left_logged) 끝난 배송이다 → 다음 배송을 받는다
        j = self.judge
        if j.state == "delivering" or (j.state == "violation" and not (j.delivery and j.delivery.left_logged)):
            return {**info, "ok": False, "reason": "이미 배송 중이에요"}
        self.db.execute("INSERT INTO used (key, at) VALUES (?, ?)", (key, clock.now().isoformat()))
        self.db.commit()
        self.unit = unit                               # 이번 배송이 끝날 때까지 이 세대의 현관
        self.devices.open_lock()
        if config.SHARED_LOBBY_DOOR:
            threading.Thread(target=open_lobby_door, daemon=True).start()
        self._record(self.judge.unlock(Delivery(company=info["company"], invoice=info["invoice"]), snap, time.monotonic()))
        return {**info, "ok": True, "reason": f"{unit[1]}호 택배 · 처음 사용 · 중문 닫힘", "online": server is not None}

    # ---------- 센서 ----------
    def tick(self) -> None:
        with self.lock:
            snap = self.devices.read()
            events = self.judge.update(snap, time.monotonic())
            self.devices.set_buzzer(self.judge.alarm)
            if snap.as_dict() != getattr(self, "_last_snap", None):
                self._last_snap = snap.as_dict()
                self.version += 1
            self._record(events)

    def alarm_off(self) -> None:
        with self.lock:
            self._record(self.judge.alarm_off(time.monotonic()))
            self.devices.set_buzzer(False)

    def reset(self) -> None:
        with self.lock:
            self.judge.reset()
            self.unit = (config.DONG, config.HO)
            self.scans = []
            self.db.execute("DELETE FROM used")
            self.db.commit()
            self.devices.set_buzzer(False)
            self.version += 1

    def state(self) -> dict:
        with self.lock:
            j, d = self.judge, self.judge.delivery
            now = time.monotonic()
            dwell = int(now - d.entered_at) if d and d.entered_at and d.left_at is None else 0
            return {
                "unit": {"dong": self.unit[0], "ho": self.unit[1]}, "version": self.version,
                "devices": "hardware" if self.devices.real else "virtual", "parts": self.devices.parts,
                "sensors": self.devices.read().as_dict(), "locked": self.devices.locked, "buzzer": j.alarm,
                "state": j.state, "dwell": dwell, "dwell_limit": config.DWELL_WARN_SECONDS,
                "delivery": None if d is None else {"company": d.company, "invoice": d.invoice, "violation": d.violation,
                                                    "placed_g": round(d.placed_g), "door_opened": d.door_opened},
                "events": [{**e, "ago": int(now - e["t"]), "t": None} for e in j.events[-20:]],
                "scans": self.scans[-10:],
            }


def create_app(home: Home, inbox=None) -> Flask:
    app = Flask(__name__)

    def local_only():
        return request.remote_addr in ("127.0.0.1", "::1")

    @app.get("/api/state")
    def state():
        return jsonify(home.state())

    @app.post("/api/scan")
    def scan():
        text = str((request.get_json(silent=True) or {}).get("text", ""))
        if not text:
            return jsonify(ok=False, reason="QR 문자열이 없어요"), 400
        return jsonify(home.scan(text))

    @app.post("/api/frame")
    def frame():
        """도어락 카메라 대신: 단지 서버가 넘겨주는 발표자 iPad 카메라 프레임 (JPEG). 이 Pi 안에서만."""
        from common.remote_camera import FRAME_MAX_BYTES
        if inbox is None:
            return jsonify(ok=False), 404
        if not local_only():
            return jsonify(ok=False), 403
        data = request.get_data()
        if not data or len(data) > FRAME_MAX_BYTES:
            return jsonify(ok=False, reason="프레임이 비었거나 너무 커요"), 400
        inbox.put(data)
        return jsonify(ok=True)

    @app.post("/api/sensors")
    def sensors():
        """비상용: 센서가 없거나 고장 났을 때 테스트 패널에서 값을 넣는다."""
        home.devices.set(**(request.get_json(silent=True) or {}))
        home.tick()
        return jsonify(ok=True, sensors=home.devices.read().as_dict())

    @app.post("/api/io")
    def io():
        """세대 도어락 ESP32: 홀 센서(현관문) 값·초음파 거리를 받고, 도어락(locked)·부저(buzzer) 상태를 돌려준다."""
        if not isinstance(home.devices, RemoteDevices):
            return jsonify(ok=False, reason="세대 부품이 ESP32 모드가 아니에요 (config.HOME_IO)"), 409
        body = request.get_json(silent=True) or {}
        out = home.devices.report(body.get("door_open", False), body.get("inner_open", False),
                                  body.get("distance_cm"), body.get("pressure_raw"))
        home.tick()
        return jsonify(ok=True, **out)

    @app.post("/api/alarm/off")
    def alarm_off():
        home.alarm_off()
        return jsonify(ok=True)

    @app.post("/api/reset")
    def reset():
        if not local_only():
            return jsonify(ok=False), 403
        home.reset()
        if not home.devices.real:
            home.devices.set(zone="none", count=0, door_open=False, inner_open=False, weight_g=0)
        return jsonify(ok=True)

    return app


def run_loop(home: Home, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            home.tick()
        except Exception:
            log.exception("판정 오류")
        stop.wait(0.2)


def door_camera_loop(home: Home, inbox, stop: threading.Event) -> None:
    from common.remote_camera import dedupe, iter_remote_codes
    try:
        for text, _ in dedupe(iter_remote_codes(inbox, stop=stop), ignore_seconds=5.0):
            result = home.scan(text)
            print(f"[도어락 카메라] {'열림' if result.get('ok') else '거부'} · {result.get('reason', '')}")
    except Exception as error:            # OpenCV가 없는 컴퓨터 등
        print(f"[도어락 카메라] iPad 카메라로 QR을 읽을 수 없어요: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(description="세대 모듈 (현관 한정 실내 배송)")
    parser.add_argument("--gpio", action="store_true", help="Pi 부품 사용 (레이더·리드 스위치·릴레이·부저·무게)")
    parser.add_argument("--port", type=int, default=config.WEB_PORT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    if args.gpio and config.HOME_IO == "gpio":
        devices = HardwareDevices()
    elif config.HOME_IO == "esp32":
        devices = RemoteDevices()
    else:
        devices = VirtualDevices()
    home = Home(devices, load_trusted_keys(config.TRUSTED_KEYS_DIR))
    stop = threading.Event()
    threading.Thread(target=run_loop, args=(home, stop), daemon=True).start()
    # 도어락 카메라: 발표자 iPad 카메라 프레임에서 QR을 읽는다 (전용 카메라를 달기 전까지)
    from common.remote_camera import FrameInbox
    inbox = FrameInbox()
    threading.Thread(target=door_camera_loop, args=(home, inbox, stop), daemon=True).start()
    mode = ("ESP32 기다리는 중 (/api/io)" if isinstance(devices, RemoteDevices)
            else "부품 사용" if devices.real else "부품 없음(테스트 패널로 센서 값)")
    print(f"세대 모듈 {config.DONG}동 {config.HO}호 · {mode} · :{args.port}")
    try:
        create_app(home, inbox).run(host="0.0.0.0", port=args.port, threaded=True, use_reloader=False)
    finally:
        stop.set()
        devices.close()


if __name__ == "__main__":
    main()
