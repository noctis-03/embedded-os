"""테스트 패널 (개발·시연용, 포트 8100). 버튼 하나로 여러 상황의 QR을 로비폰에 보낸다.

카메라 앞에 QR을 보여 주는 대신 로비폰의 /api/scan 으로 QR 문자열을 넣는다.
이 패널은 시스템의 구성 요소가 아니라 '테스트 도구'라서, 택배사 개인키로 QR을 만들고
가짜 방문자 폰(P-256 키)을 직접 흉내 낸다. 실제 로비폰 코드는 공개키만 쓴다.
"""
import base64
import datetime as dt
import logging
import random
import threading
import time

import requests
import urllib3
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from flask import Flask, jsonify, render_template, request

from common.tokens import b64u_encode, load_private_key, make_parcel_token
from common.visitor_token import current_slot, signed_message
from common import clock
from common import complex as cx
from courier_server.keygen import KEYS_DIR
from lobby import config as lobby_config
from lobby.verify_cli import tamper

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

APT_URL = "https://127.0.0.1:5000"
LOBBY_URL = f"http://127.0.0.1:{lobby_config.WEB_PORT}"

SCENARIOS = {
    "parcel_ok": ("택배", "정상 택배", "허용"),
    "parcel_reuse": ("택배", "같은 QR 다시", "거부: 이미 사용됨"),
    "parcel_other_dong": ("택배", "다른 동 택배", "거부"),
    "parcel_late": ("택배", "배송 시간 지남", "거부"),
    "parcel_forged": ("택배", "위조 (호수 몰래 변경)", "거부: 서명 불일치"),
    "parcel_unknown": ("택배", "등록 안 된 택배사", "거부"),
    "visitor_ok": ("방문자", "정상 방문자", "허용"),
    "visitor_reuse": ("방문자", "같은 초대로 다시", "거부: 이미 사용됨"),
    "visitor_captured": ("방문자", "90초 전 캡처한 QR", "거부: 만료"),
    "visitor_other_phone": ("방문자", "링크를 다른 폰에서 사용", "거부: 다른 기기"),
    "visitor_wrong_time": ("방문자", "방문 시간 전", "거부"),
}


class FakePhone:
    """방문자 폰의 WebCrypto와 같은 방식으로 서명한다 (P-256, r||s 64바이트)."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())

    def public_b64(self) -> str:
        der = self.key.public_key().public_bytes(serialization.Encoding.DER,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
        return base64.b64encode(der).decode()

    def token(self, invite_id: str, slot: int | None = None) -> str:
        slot = current_slot() if slot is None else slot
        r, s = decode_dss_signature(self.key.sign(signed_message(invite_id, slot),
                                                  ec.ECDSA(hashes.SHA256())))
        return f"V1.{invite_id}.{slot}.{b64u_encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


HOME_URL = f"http://127.0.0.1:{cx.HOME_PORT}"
# 세대 모듈(실내 택배 배달 서비스): 도어락 QR + 비상용 센서 값 (센서가 없거나 고장 났을 때)
HOME_SCANS = {
    "door_ok": ("정상 택배 (1203호)", "도어락 열림"),
    "door_other": ("다른 세대 택배 (503호)", "도어락 열림: 503호 현관으로"),
    "door_reuse": ("같은 QR 다시", "거부: 이미 씀"),
}
HOME_SENSORS = {
    "zone_entry": ("현관에 사람", {"zone": "entry", "count": 1}),
    "zone_living": ("거실 쪽 진입", {"zone": "living", "count": 1}),
    "zone_none": ("사람 없음", {"zone": "none", "count": 0}),
    "two": ("2명 감지", {"zone": "entry", "count": 2}),
    "door_open": ("현관문 열기", {"door_open": True}),
    "door_close": ("현관문 닫기", {"door_open": False}),
    "inner_open": ("중문 열기", {"inner_open": True}),
    "inner_close": ("중문 닫기", {"inner_open": False}),
    "placed": ("택배 놓기 2.4kg", {"weight_g": 2400}),
    "taken": ("매트 비우기", {"weight_g": 0}),
}


class Panel:
    def __init__(self, apt_url: str = APT_URL, lobby_url: str = LOBBY_URL):
        self.apt_url = apt_url
        self.lobby_url = lobby_url
        self.dong = cx.REAL_DONG          # 지금 QR을 보낼 로비폰의 동
        self.last_parcel = None
        self.last_visitor = None          # (초대ID, 폰)
        self.lock = threading.Lock()

    # ---------- 재료 만들기 ----------
    def use_lobby(self, dong: str) -> None:
        """QR을 보낼 로비폰 고르기 (101 실제, 102·103 가상)."""
        if dong not in cx.LOBBY_PORTS:
            raise LookupError(f"없는 동이에요: {dong}")
        self.dong = dong
        self.lobby_url = f"http://127.0.0.1:{cx.LOBBY_PORTS[dong]}"

    def parcel(self, dong=None, window="00:00-23:59", company="CJ", key=None) -> str:
        dong = dong or self.dong
        key = key or load_private_key(KEYS_DIR / "CJ.pem")
        invoice = "".join(random.choices("0123456789", k=10))
        return make_parcel_token(key, company, dong, "1203", clock.today().isoformat(),
                                 window, invoice)

    def invite(self, start_h: float = -1, end_h: float = 2) -> str:
        now = clock.now()
        res = requests.post(f"{self.apt_url}/invites", verify=False, allow_redirects=False,
                            timeout=3, data={
                                "dong": self.dong, "ho": "1203",
                                "start": (now + dt.timedelta(hours=start_h)).strftime("%Y-%m-%dT%H:%M"),
                                "end": (now + dt.timedelta(hours=end_h)).strftime("%Y-%m-%dT%H:%M")})
        return res.headers["Location"].rsplit("/", 1)[-1]

    def registered_visitor(self, start_h: float = -1, end_h: float = 2):
        invite_id, phone = self.invite(start_h, end_h), FakePhone()
        requests.post(f"{self.apt_url}/api/visitor/{invite_id}/register", verify=False,
                      timeout=3, json={"pub": phone.public_b64()})
        return invite_id, phone

    def build(self, name: str) -> str:
        if name == "parcel_ok":
            self.last_parcel = self.parcel()
            return self.last_parcel
        if name == "parcel_reuse":
            if not self.last_parcel:
                raise LookupError("먼저 '정상 택배'를 눌러 주세요")
            return self.last_parcel
        if name == "parcel_other_dong":
            return self.parcel(dong=next(d for d in cx.DONGS if d != self.dong))
        if name == "parcel_late":
            return self.parcel(window="00:00-00:01")
        if name == "parcel_forged":
            return tamper(self.parcel())
        if name == "parcel_unknown":
            return self.parcel(company="XX", key=Ed25519PrivateKey.generate())
        if name == "visitor_ok":
            self.last_visitor = self.registered_visitor()
            return self.last_visitor[1].token(self.last_visitor[0])
        if name == "visitor_reuse":
            if not self.last_visitor:
                raise LookupError("먼저 '정상 방문자'를 눌러 주세요")
            return self.last_visitor[1].token(self.last_visitor[0])
        if name == "visitor_captured":
            invite_id, phone = self.registered_visitor()
            return phone.token(invite_id, current_slot() - 3)
        if name == "visitor_other_phone":
            invite_id, _ = self.registered_visitor()
            return FakePhone().token(invite_id)
        if name == "visitor_wrong_time":
            invite_id, phone = self.registered_visitor(start_h=2, end_h=4)
            return phone.token(invite_id)
        raise KeyError(name)

    # ---------- 세대 모듈 ----------
    def home_scan(self, name: str) -> dict:
        if name == "door_ok":
            self.last_door = make_parcel_token(load_private_key(KEYS_DIR / "CJ.pem"), "CJ", cx.HOME_DONG, cx.HOME_HO,
                                               clock.today().isoformat(), "00:00-23:59",
                                               "".join(random.choices("0123456789", k=10)))
            token = self.last_door
        elif name == "door_other":                   # 모형 현관은 찍은 QR의 세대라서 503호로 열린다
            self.last_door = token = make_parcel_token(load_private_key(KEYS_DIR / "CJ.pem"), "CJ", cx.HOME_DONG, "503",
                                      clock.today().isoformat(), "00:00-23:59", "".join(random.choices("0123456789", k=10)))
        elif name == "door_reuse":
            if not getattr(self, "last_door", None):
                raise LookupError("먼저 '정상 택배'를 눌러 주세요")
            token = self.last_door
        else:
            raise KeyError(name)
        res = requests.post(f"{HOME_URL}/api/scan", json={"text": token}, timeout=3).json()
        return {"token": token, "allowed": res.get("ok"), "title": "도어락 열림" if res.get("ok") else "도어락 거부",
                "reason": res.get("reason", ""), "label": "세대 도어락 (찍은 택배 QR의 세대)"}

    def home_sensor(self, name: str) -> dict:
        label, values = HOME_SENSORS[name]
        requests.post(f"{HOME_URL}/api/sensors", json=values, timeout=3).raise_for_status()
        return {"allowed": True, "title": f"센서 값: {label}", "reason": "비상용 (실제 센서 대신)", "label": "세대 모듈"}

    # ---------- 로비폰에 보내고 결과 기다리기 ----------
    def send(self, text: str, wait_seconds: float = 6.0) -> dict:
        before = requests.get(f"{self.lobby_url}/api/state", timeout=2).json()["version"]
        requests.post(f"{self.lobby_url}/api/scan", json={"text": text}, timeout=2).raise_for_status()
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            state = requests.get(f"{self.lobby_url}/api/state", timeout=2).json()
            if state["version"] > before and state["status"] in ("allowed", "denied"):
                return {"allowed": state["status"] == "allowed", "title": state["title"],
                        "reason": state["reason"], "label": state["label"]}
            time.sleep(0.15)
        return {"allowed": None, "title": "결과를 받지 못했어요", "reason": "로비폰 응답 없음",
                "label": ""}

    def run(self, name: str, dong: str | None = None) -> dict:
        with self.lock:                     # 버튼을 연달아 눌러도 하나씩 처리
            if dong:
                self.use_lobby(dong)
            token = self.build(name)
            return {"token": token, **self.send(token)}


def create_app(panel: Panel | None = None) -> Flask:
    panel = panel or Panel()
    app = Flask(__name__)

    @app.get("/")
    def page():
        groups = {}
        for key, (group, label, expect) in SCENARIOS.items():
            groups.setdefault(group, []).append({"key": key, "label": label, "expect": expect})
        return render_template("panel.html", groups=groups, lobby_ports=cx.LOBBY_PORTS,
                               real=cx.REAL_DONG, home_scans=HOME_SCANS, home_sensors=HOME_SENSORS,
                               home=f"{cx.HOME_DONG}동 {cx.HOME_HO}호")

    @app.post("/api/home/<kind>/<name>")
    def home(kind, name):
        try:
            if kind == "scan" and name in HOME_SCANS:
                return jsonify(ok=True, name=HOME_SCANS[name][0], **panel.home_scan(name))
            if kind == "sensor" and name in HOME_SENSORS:
                return jsonify(ok=True, name=HOME_SENSORS[name][0], **panel.home_sensor(name))
            return jsonify(ok=False, error="없는 버튼"), 404
        except LookupError as error:
            return jsonify(ok=False, error=str(error)), 400
        except requests.RequestException:
            return jsonify(ok=False, error="세대 모듈(:8200)에 연결할 수 없어요"), 503

    @app.post("/api/run/<name>")
    def run(name):
        if name not in SCENARIOS:
            return jsonify(ok=False, error="없는 시나리오"), 404
        try:
            dong = str((request.get_json(silent=True) or {}).get("lobby", "")) or None
            return jsonify(ok=True, name=SCENARIOS[name][1], **panel.run(name, dong))
        except LookupError as error:
            return jsonify(ok=False, error=str(error)), 400
        except requests.RequestException:
            return jsonify(ok=False, error="단지 서버나 로비폰에 연결할 수 없어요"), 503

    @app.post("/api/send")
    def send():
        body = request.get_json(silent=True) or {}
        text = str(body.get("text", "")).strip()
        if not text:
            return jsonify(ok=False, error="QR 문자열을 넣어 주세요"), 400
        try:
            with panel.lock:
                if body.get("lobby"):
                    panel.use_lobby(str(body["lobby"]))
                return jsonify(ok=True, name="직접 입력", token=text, **panel.send(text))
        except LookupError as error:
            return jsonify(ok=False, error=str(error)), 400
        except requests.RequestException:
            return jsonify(ok=False, error="로비폰에 연결할 수 없어요"), 503

    return app


def start(port: int = 8100) -> None:
    import flask.cli
    flask.cli.show_server_banner = lambda *args, **kwargs: None    # "Serving Flask app" 줄 숨기기
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app = create_app()
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port, threaded=True,
                                            use_reloader=False), daemon=True).start()
