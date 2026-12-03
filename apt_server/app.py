"""단지 서버 (관리사무소 역할). 시연에서는 로비폰과 같은 Pi에서 별도 프로그램으로 실행한다.

    python3 -m apt_server.app           # https://<Pi 주소>:5000 (인증서는 자동으로 만든다)

화면  (모든 기기는 https://<Pi 주소>:5000 하나로 들어와서 역할을 고른다)
  /                 역할 선택 (폰): 입주민(동·호 고르기)·방문자·택배기사. 발표자 iPad는 /present
  /setup            시연 준비 (Pi 모니터): 발표자 QR → iPad로 찍으면 발표자 기기로 지정 → 로비폰 화면으로
  /present          발표자 홈 (iPad): 참여 QR, 참여한 기기, 상황별 시연(테스트 패널), 두 시연 버튼
  /present/office   관리사무소 시연: 3D 현황 + 출입 기록·방문 초대·택배(폐기)·기기   (예전 /admin)
  /present/courier  택배사 서버 시연: 배송 일정표 (만드는 중)
  /visit            방문자 초대함 (시뮬레이션: 받은 초대를 골라 연다)
  /courier          택배기사 단말 (택배사 서버에서 서명된 QR을 받아 보여 준다)
  /home/<동>/<호>   입주민 화면 (폰): 방문자 초대 만들기 → QR로 방문자 폰에 전달, 초대 상태·취소
  /home/<동>/<호>/shop     쇼핑: 상품 주문 → 택배사 서버에 배송 요청 (배송일만 고름)
  /home/<동>/<호>/parcels  내 택배: 배송 일정·상태
  /v/<id>           방문자 페이지: 기기 등록 후 30초마다 새 QR 표시

API (로비폰이 호출)
  POST /api/visitor/verify   방문자 QR 검증 + 1회 사용 처리
  POST /api/parcel/use       택배 QR 단지 전체 1회 사용·폐기 확인
  POST /api/parcel/sync      오프라인 동안 쓴 택배 QR 동기화 (중복 사용 찾기)
  POST /api/parcel/reuse     로비폰이 스스로 막은 재사용 알림 (횟수만 센다)
  POST /api/log              로비폰의 판정 결과 기록
"""
import datetime as dt
import io
import re
import secrets
import threading
import time

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for

from apt_server.db import now_text, session
from common import clock
from common import complex as cx
from common.tokens import TokenError
from common.visitor_token import (
    SLOT_SECONDS,
    SLOT_TOLERANCE,
    current_slot,
    load_device_key,
    parse_visitor_token,
    verify_device_signature,
)

app = Flask(__name__)
app.config["DB_PATH"] = None          # 테스트에서 바꿀 수 있게
app.config["COURIER_URL"] = "http://127.0.0.1:7000"   # 택배사 서버
app.config["PANEL_URL"] = "http://127.0.0.1:8100"     # 테스트 패널 (시연 버튼이 거쳐 간다)

ROLES = ["resident", "visitor", "stranger", "courier", "lobby", "admin", "panel", "presenter"]
PRESENCE_SECONDS = 12
LOBBY_ONLINE_SECONDS = 7                          # 로비폰은 3초마다 서버에 묻는다
_presence: dict[str, dict] = {}                   # 기기 ID → {role, seen, kind, detail}
_lobbies: dict[str, tuple[bool, float]] = {}      # 동 → (가상 여부, 마지막 신호 시각)
_presence_lock = threading.Lock()
_phone_no: dict[str, int] = {}                    # 방문자 기기 ID → 번호 ('방문자 폰 1'), 접속 순서대로
_captures: dict[str, dict] = {}                   # 화면에 떠 있는 QR (미확인 방문자 폰의 '캡처' 시연용)
CAPTURE_SECONDS = 15                              # 이 시간 안에 다시 알린 QR만 '지금 떠 있음'


def device_kind(user_agent: str) -> str:
    ua = user_agent or ""
    if "iPad" in ua or ("Macintosh" in ua and "Mobile" in ua):
        return "iPad"
    for name, label in (("iPhone", "아이폰"), ("Android", "안드로이드"), ("Windows", "윈도우"),
                        ("Macintosh", "맥"), ("Linux", "리눅스")):
        if name in ua:
            return label
    return "기기"


def mark_present(device: str, role: str, kind: str = "", detail: str = "") -> None:
    if role in ROLES and device and len(device) <= 40:
        with _presence_lock:
            _presence[device] = {"role": role, "seen": time.monotonic(), "kind": kind[:20],
                                 "detail": detail[:40]}
            if role == "visitor" and device not in _phone_no:
                _phone_no[device] = max(_phone_no.values(), default=0) + 1


def phone_label(device: str) -> str:
    """초대받은 방문자 폰의 이름. 입주민이 초대할 때 이 이름으로 고른다."""
    with _presence_lock:
        n = _phone_no.get(device)
    return f"방문자 폰 {n}" if n else ""


ROLE_NAMES = {"resident": "입주민", "visitor": "방문자", "stranger": "미확인 방문자", "courier": "택배기사",
              "lobby": "로비폰", "admin": "관리사무소", "panel": "테스트 패널",
              "presenter": "발표자"}


def honor(guest: str) -> str:
    """사람 이름에는 '님'을 붙이고, 입주민이 고른 기기 이름('방문자 폰 1')에는 붙이지 않는다."""
    return guest if guest.startswith("방문자") else f"{guest}님"


app.jinja_env.filters["honor"] = honor


@app.context_processor
def role_names():
    return {"role_names": ROLE_NAMES}


@app.before_request
def note_lobby():
    """로비폰 프로그램은 3초마다 서버에 묻는다 → 그 신호로 '연결됨' 표시."""
    if request.headers.get("X-Device") == "lobby":
        dong = request.headers.get("X-Lobby-Dong", "?")[:4]
        mark_present("lobby:" + dong, "lobby")
        if dong in cx.DONGS:
            with _presence_lock:
                _lobbies[dong] = (request.headers.get("X-Lobby-Kind") == "virtual", time.monotonic())


def db():
    return session(app.config["DB_PATH"])


def parse_local(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


# ---------------- 역할 선택 ----------------

@app.get("/")
def hub():
    # Pi(또는 개발 컴퓨터) 자신의 화면에서 처음 열면, 발표자가 정해지기 전까지는 시연 준비 화면으로
    if _is_pi_itself() and not request.args.get("skip"):
        with _presenter_lock:
            if not _presenter["device"]:
                return redirect(url_for("setup"))
    return render_template("hub.html", complex={"dongs": cx.DONGS, "real": cx.REAL_DONG,
                                                "floors": cx.FLOORS, "units": cx.UNITS_PER_FLOOR})


@app.post("/api/hub/ping")
def hub_ping():
    data = request.get_json(silent=True) or {}
    device = str(data.get("device", ""))
    mark_present(device, str(data.get("role", "")),
                 device_kind(request.headers.get("User-Agent", "")), str(data.get("detail", "")))
    return jsonify(ok=True, label=phone_label(device))


def live_devices(me: str = "") -> list[dict]:
    now = time.monotonic()
    with _presence_lock:
        for device, info in list(_presence.items()):
            if now - info["seen"] > PRESENCE_SECONDS:
                del _presence[device]
        return [{"role": i["role"], "role_name": ROLE_NAMES.get(i["role"], i["role"]),
                 "kind": i["kind"], "ago": int(now - i["seen"]),
                 "detail": (f"방문자 폰 {_phone_no[d]}" if i["role"] == "visitor" and d in _phone_no
                            else "미확인 방문자" if i["role"] == "stranger" else i["detail"]),
                 "me": bool(me) and d == me}
                for d, i in _presence.items() if not d.startswith("lobby:")]


@app.get("/api/hub/devices")
def hub_devices():
    return jsonify(devices=live_devices(request.args.get("me", "")))


@app.get("/api/hub/status")
def hub_status():
    live_devices()                                   # 오래된 신호 정리
    counts = {role: 0 for role in ROLES}
    with _presence_lock:
        for info in _presence.values():
            counts[info["role"]] += 1
    return jsonify(counts=counts)


# ---------------- 관리사무소 3D 현황 ----------------

_DONG_RE = re.compile(r"(\d+)동")
_UNIT_RE = re.compile(r"(\d+)동 (\d+)호")
_DOOR_RE = re.compile(r"\d+동 \d+호 현관")


def _event(row) -> dict:
    lobby = _DONG_RE.match(row["lobby"] or "")
    unit = _UNIT_RE.search(row["detail"] or "")
    return {"id": row["id"], "time": (row["ts"] or "")[11:19], "lobby": row["lobby"],
            "dong": lobby.group(1) if lobby else None, "kind": row["kind"],
            "allowed": bool(row["allowed"]), "reason": row["reason"],
            "out": (row["reason"] or "").startswith("방문 끝"),            # 방문자가 '나가기'를 누름 (입장 아님)
            "door": bool(_DOOR_RE.search(row["lobby"] or "")),            # 세대 도어락(실내 배송) 사건: 공동현관이 아님
            "unit": {"dong": unit.group(1), "ho": unit.group(2)} if unit else None}


@app.get("/admin")
@app.get("/admin/3d")
def old_admin():
    return redirect(url_for("presenter_stage", mode="office"))


@app.get("/api/live")
def live():
    """3D 현황이 1초마다 묻는다: 로비폰 상태, 세대 상태, since 이후 새 출입 사건."""
    since = request.args.get("since", type=int)
    now = clock.now()
    now_min = now.isoformat(timespec="minutes")
    today = now.date().isoformat()
    with db() as conn:
        if since is None:
            rows = conn.execute("SELECT * FROM access_log WHERE kind != 'system' "
                                "ORDER BY id DESC LIMIT 15").fetchall()[::-1]
        else:
            rows = conn.execute("SELECT * FROM access_log WHERE id > ? AND kind != 'system' "
                                "ORDER BY id LIMIT 50", (since,)).fetchall()
        last_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM access_log").fetchone()[0]
        invites = conn.execute("SELECT * FROM invites WHERE revoked = 0 AND "
                               "(end >= ? OR used_at >= ?)", (now_min, today)).fetchall()

    rank = {"invited": 1, "opened": 2, "entered": 3}
    units: dict[tuple, dict] = {}
    for inv in invites:
        if inv["left_at"]:                               # 나간 방문자는 세대 표시에서 뺀다
            continue
        if inv["used_at"]:
            if not inv["used_at"].startswith(today):
                continue
            state, at = "entered", inv["used_at"][11:16]
        else:
            state, at = ("opened" if inv["device_pub"] else "invited"), inv["end"][11:16]
        key = (inv["dong"], inv["ho"])
        if key not in units or rank[state] > rank[units[key]["state"]]:
            units[key] = {"dong": inv["dong"], "ho": inv["ho"], "state": state, "at": at,
                          "guest": inv["guest"] or "방문자"}

    mono = time.monotonic()
    with _presence_lock:
        seen = dict(_lobbies)
    lobbies = [{"dong": d, "real": d == cx.REAL_DONG,
                "online": d in seen and mono - seen[d][1] <= LOBBY_ONLINE_SECONDS}
               for d in cx.DONGS]
    return jsonify(lobbies=lobbies, units=list(units.values()),
                   events=[_event(r) for r in rows], last_id=last_id,
                   now=now.strftime("%H:%M:%S"), clock_set=clock.is_set())


# ---------------- 발표자 화면 (iPad) ----------------
# 시연 버튼은 테스트 패널(:8100)과 로비폰(:800x)에 요청해야 하는데, https 화면에서 http 주소로는
# 브라우저가 막는다. 그래서 단지 서버가 Pi 안에서 대신 전달한다 (시연 전용, 정해진 주소만).

def _present_context() -> dict:
    import os
    ssid, _, password = os.environ.get("DEMO_WIFI", "").partition("\n")
    return {"hub_url": reachable(url_for("hub", _external=True)),
            "wifi": {"ssid": ssid, "password": password} if ssid else None,
            "complex": {"dongs": cx.DONGS, "real": cx.REAL_DONG, "floors": cx.FLOORS,
                        "units": cx.UNITS_PER_FLOOR}}


# ---------------- 발표자 기기 지정 ----------------
# Pi 모니터의 시연 준비 화면에 '발표자 QR'(한 번 쓰는 토큰 포함)을 띄운다.
# 처음 찍은 기기 하나만 발표자가 된다. 다른 폰이 같은 QR을 찍어도 발표자가 되지 않는다.

_presenter: dict = {"device": None, "kind": "", "at": None, "token": secrets.token_urlsafe(8)}
_presenter_lock = threading.Lock()


def _is_pi_itself() -> bool:
    return request.remote_addr in ("127.0.0.1", "::1")


@app.get("/setup")
def setup():
    with _presenter_lock:
        token = _presenter["token"]
    claim_url = reachable(url_for("presenter_claim", t=token, _external=True))
    return render_template("setup.html", claim_url=claim_url, **_present_context())


@app.get("/present/claim")
def presenter_claim():
    return render_template("claim.html", token=request.args.get("t", ""))


@app.post("/api/presenter/claim")
def presenter_claim_api():
    data = request.get_json(silent=True) or {}
    device, token = str(data.get("device", ""))[:40], str(data.get("token", ""))
    with _presenter_lock:
        if _presenter["device"] and _presenter["device"] == device:
            return jsonify(ok=True, already=True)
        if not device or not secrets.compare_digest(token, _presenter["token"]):
            return jsonify(ok=False, reason="만료된 발표자 QR이에요. Pi 화면의 QR을 다시 찍어 주세요."), 403
        if _presenter["device"]:
            return jsonify(ok=False, reason="이미 발표자 기기가 있어요."), 409
        _presenter.update(device=device, kind=device_kind(request.headers.get("User-Agent", "")),
                          at=clock.now().strftime("%H:%M"))
    return jsonify(ok=True)


@app.get("/api/presenter")
def presenter_state():
    me = request.args.get("me", "")
    with _presenter_lock:
        device = _presenter["device"]
    # 발표자 iPad가 지금 연 시연 화면 (Pi 모니터가 따라 바꾼다: 실내 배송 시연이면 도어락 화면)
    with _presence_lock:
        info = _presence.get(device) if device else None
        detail = info["detail"] if info and time.monotonic() - info["seen"] <= PRESENCE_SECONDS else ""
    stage = "inner" if "실내 택배" in detail else "office" if "관리사무소" in detail else \
            "courier" if "택배사" in detail else "home" if detail else ""
    with _presenter_lock:
        return jsonify(claimed=bool(_presenter["device"]), kind=_presenter["kind"], at=_presenter["at"],
                       mine=bool(me) and me == _presenter["device"], stage=stage)


@app.post("/api/presenter/reset")
def presenter_reset():
    """발표자 기기 해제: 발표자 기기 자신이나 Pi에서만. 새 QR이 만들어진다."""
    me = str((request.get_json(silent=True) or {}).get("device", ""))
    with _presenter_lock:
        if not (_is_pi_itself() or (me and me == _presenter["device"])):
            return jsonify(ok=False, reason="발표자 기기나 Pi에서만 해제할 수 있어요."), 403
        _presenter.update(device=None, kind="", at=None, token=secrets.token_urlsafe(8))
    return jsonify(ok=True)


# ---------------- 설정: 시연 시계 · 전체 초기화 (발표자 기기나 Pi에서만) ----------------

def _may_configure(device: str) -> bool:
    with _presenter_lock:
        return _is_pi_itself() or (bool(device) and device == _presenter["device"])


# ---------------- 발표자 iPad 카메라 (Pi 카메라 대신) ----------------
# 발표 화면이 카메라 프레임(JPEG)을 보내면 101동 로비폰이나 1203호 도어락(세대 모듈)으로 넘긴다.
# QR 읽기·확인·문 열기는 받는 쪽이 자기 카메라처럼 한다. 발표자 기기에서만 보낼 수 있다.
_cam_session = None                                   # 같은 연결을 계속 써서 프레임마다 새로 잇지 않는다


@app.post("/api/cam/frame")
def camera_frame():
    import requests
    from common.remote_camera import FRAME_MAX_BYTES
    global _cam_session
    if not _may_configure(request.args.get("device", "")):
        return jsonify(ok=False, error="발표자 기기에서만 카메라를 쓸 수 있어요"), 403
    target = request.args.get("target", "lobby")
    if target not in ("lobby", "door"):
        return jsonify(ok=False, error="보낼 곳은 lobby 또는 door"), 400
    data = request.get_data()
    if not data or len(data) > FRAME_MAX_BYTES:
        return jsonify(ok=False, error="프레임이 비었거나 너무 커요"), 400
    port = cx.LOBBY_PORTS[cx.REAL_DONG] if target == "lobby" else cx.HOME_PORT
    if _cam_session is None:
        _cam_session = requests.Session()
    try:
        res = _cam_session.post(f"http://127.0.0.1:{port}/api/frame", data=data, timeout=2,
                                headers={"Content-Type": "image/jpeg"})
    except requests.RequestException:
        name = f"{cx.REAL_DONG}동 로비폰" if target == "lobby" else "세대 모듈(도어락)"
        return jsonify(ok=False, error=f"{name}에 연결할 수 없어요"), 502
    return jsonify(ok=res.ok), (200 if res.ok else 502)


@app.get("/api/clock")
def clock_state():
    now = clock.now()
    return jsonify(epoch=clock.time(), set=clock.is_set(), date=now.date().isoformat(),
                   time=now.strftime("%H:%M:%S"))


@app.post("/api/clock")
def clock_set():
    data = request.get_json(silent=True) or {}
    if not _may_configure(str(data.get("device", ""))):
        return jsonify(ok=False, error="발표자 기기나 Pi에서만 바꿀 수 있어요"), 403
    if data.get("real"):
        clock.reset()
        return jsonify(ok=True)
    try:
        date = dt.date.fromisoformat(str(data.get("date") or clock.today().isoformat()))
        hour, minute = (int(x) for x in str(data.get("time", "")).split(":")[:2])
        target = dt.datetime.combine(date, dt.time(hour, minute))
    except (ValueError, TypeError):
        return jsonify(ok=False, error="날짜·시각 형식 오류"), 400
    clock.set_to(target)
    return jsonify(ok=True)


@app.post("/api/reset-all")
def reset_all():
    """시연 데이터 전체 초기화: 초대·택배 사용·출입 기록, 배송 일정, 로비폰 3대의 기록.
    키·인증서·발표자 지정·시연 시계는 그대로."""
    import requests
    data = request.get_json(silent=True) or {}
    if not _may_configure(str(data.get("device", ""))):
        return jsonify(ok=False, error="발표자 기기나 Pi에서만 초기화할 수 있어요"), 403
    with db() as conn:
        for table in ("invites", "parcels", "access_log", "home_events"):
            conn.execute(f"DELETE FROM {table}")
    with _presence_lock:
        _captures.clear()
    done = {"단지 서버": True}
    try:
        done["세대 모듈"] = requests.post(f"http://127.0.0.1:{cx.HOME_PORT}/api/reset", timeout=3).ok
    except requests.RequestException:
        done["세대 모듈"] = False
    try:
        done["택배사 서버"] = requests.post(f"{app.config['COURIER_URL']}/api/reset", timeout=3).ok
    except requests.RequestException:
        done["택배사 서버"] = False
    for dong, port in cx.LOBBY_PORTS.items():
        try:
            done[f"{dong}동 로비폰"] = requests.post(f"http://127.0.0.1:{port}/api/reset", timeout=3).ok
        except requests.RequestException:
            done[f"{dong}동 로비폰"] = False
    return jsonify(ok=all(done.values()), done=done)


@app.get("/present")
def presenter():
    return render_template("present.html", role="presenter", role_detail="발표자 홈",
                           **_present_context())


@app.get("/present/<mode>")
def presenter_stage(mode):
    old = {"free": "office", "scenarios": "courier"}
    if mode in old:
        return redirect(url_for("presenter_stage", mode=old[mode]))
    if mode == "office":
        return render_template("present_office.html", role="presenter", role_detail="관리사무소 시연",
                               **_present_context())
    if mode == "courier":
        return render_template("present_courier.html", role="presenter", role_detail="택배사 서버 시연",
                               dates=delivery_dates(clock.now()), **_present_context())
    if mode == "inner":
        return render_template("present_inner.html", role="presenter", role_detail="실내 택배 배달 서비스 시연",
                               home={"dong": cx.HOME_DONG, "ho": cx.HOME_HO}, **_present_context())
    abort(404)


# ---------------- 실내 택배 배달 서비스 (세대 모듈 :8200 과 주고받는다) ----------------

def home_consent(dong: str, ho: str) -> bool:
    with db() as conn:
        row = conn.execute("SELECT inner_delivery FROM home_settings WHERE dong = ? AND ho = ?", (dong, ho)).fetchone()
    return True if row is None else bool(row["inner_delivery"])


@app.post("/api/home/verify")
def home_verify():
    """세대 도어락이 묻는다: 이 택배가 취소됐는지, 이 집이 실내 배송에 동의했는지."""
    data = request.get_json(silent=True) or {}
    with db() as conn:
        row = conn.execute("SELECT * FROM parcels WHERE key = ?", (str(data.get("key", "")),)).fetchone()
    return jsonify(revoked=bool(row and row["revoked"]), lobby_passed=bool(row and row["used_at"]),
                   consent=home_consent(str(data.get("dong", "")), str(data.get("ho", ""))))


@app.post("/api/home/event")
def home_event():
    """세대 모듈의 판정 사건 기록 (입주민 알림 · 발표자 화면)."""
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return jsonify(ok=False), 403
    d = request.get_json(silent=True) or {}
    with db() as conn:
        conn.execute("INSERT INTO home_events (ts, dong, ho, kind, level, text, company, invoice) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (str(d.get("ts") or now_text()), str(d.get("dong", "")), str(d.get("ho", "")),
                      str(d.get("kind", ""))[:20], str(d.get("level", "info"))[:8], str(d.get("text", ""))[:200],
                      str(d.get("company", ""))[:10], str(d.get("invoice", ""))[:20]))
        if d.get("kind") == "unlock":                  # 관리사무소 출입 기록에도 남긴다
            conn.execute("INSERT INTO access_log (ts, lobby, kind, allowed, reason, detail) VALUES (?, ?, 'parcel', 1, ?, ?)",
                         (now_text(), f"{d.get('dong')}동 {d.get('ho')}호 현관", "실내 배송 · 도어락 QR 확인",
                          f"{d.get('dong')}동 {d.get('ho')}호 {d.get('company')}:{d.get('invoice')}"))
    return jsonify(ok=True)


def home_events_for(dong: str, ho: str, since: int = 0, limit: int = 30) -> list[dict]:
    with db() as conn:
        rows = conn.execute("SELECT * FROM home_events WHERE dong = ? AND ho = ? AND id > ? ORDER BY id DESC LIMIT ?",
                            (dong, ho, since, limit)).fetchall()
    return [{"id": r["id"], "time": r["ts"][11:19], "kind": r["kind"], "level": r["level"], "text": r["text"],
             "company": r["company"], "invoice": r["invoice"]} for r in rows]


@app.get("/home/<dong>/<ho>/inner.json")
def resident_inner(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    return jsonify(consent=home_consent(dong, ho), events=home_events_for(dong, ho, limit=15))


@app.post("/home/<dong>/<ho>/consent")
def resident_consent(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    on = bool((request.get_json(silent=True) or {}).get("on"))
    with db() as conn:
        conn.execute("INSERT INTO home_settings (dong, ho, inner_delivery) VALUES (?, ?, ?) "
                     "ON CONFLICT(dong, ho) DO UPDATE SET inner_delivery = excluded.inner_delivery", (dong, ho, int(on)))
    return jsonify(ok=True, consent=on)


@app.post("/home/<dong>/<ho>/alarm/off")
def resident_alarm_off(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    if (dong, ho) != home_unit():                      # 지금 모형 현관이 이 집일 때만
        return jsonify(ok=False), 404
    return _forward("POST", f"http://127.0.0.1:{cx.HOME_PORT}/api/alarm/off", {})


def home_unit() -> tuple[str, str]:
    """모형 현관이 지금 어느 세대인지 (도어락에 찍힌 택배 QR의 세대). 세대 모듈이 꺼져 있으면 기본 세대."""
    import requests
    try:
        u = requests.get(f"http://127.0.0.1:{cx.HOME_PORT}/api/state", timeout=1.5).json()["unit"]
        return str(u["dong"]), str(u["ho"])
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return cx.HOME_DONG, cx.HOME_HO


@app.get("/present/api/home/state")
def present_home_state():
    """발표자 화면: 세대 모듈 상태 + 단지 서버가 아는 것(공동현관 통과, 사건 기록)."""
    import requests
    try:
        state = requests.get(f"http://127.0.0.1:{cx.HOME_PORT}/api/state", timeout=1.5).json()
        state["ok"] = True
    except (requests.RequestException, ValueError):
        state = {"ok": False}
    d = state.get("delivery") or {}
    lobby = None
    if d.get("invoice"):
        with db() as conn:
            row = conn.execute("SELECT used_at FROM parcels WHERE key = ?", (f"{d['company']}:{d['invoice']}",)).fetchone()
        lobby = row["used_at"][11:19] if row and row["used_at"] else None
    # 모형 현관은 지금 배송의 세대 (도어락에 찍힌 택배 QR의 세대)
    unit = state.get("unit") or {}
    dong, ho = str(unit.get("dong") or cx.HOME_DONG), str(unit.get("ho") or cx.HOME_HO)
    with db() as conn:
        passed = conn.execute("SELECT id, ts, detail FROM access_log WHERE kind = 'parcel' AND allowed = 1 "
                              "AND lobby LIKE ? ORDER BY id DESC LIMIT 1", (f"{dong}동 공동현관%",)).fetchone()
    now = clock.now()
    return jsonify(home=state, lobby_passed_at=lobby, unit={"dong": dong, "ho": ho},
                   last_lobby_parcel={"id": passed["id"], "time": passed["ts"][11:19]} if passed else None,
                   events=home_events_for(dong, ho), consent=home_consent(dong, ho),
                   now=now.strftime("%H:%M:%S"), clock_set=clock.is_set())


@app.post("/present/api/home/alarm-off")
def present_home_alarm_off():
    return _forward("POST", f"http://127.0.0.1:{cx.HOME_PORT}/api/alarm/off", {})


def _forward(method: str, url: str, body=None):
    import requests
    try:
        res = requests.request(method, url, json=body, timeout=12)
    except requests.RequestException:
        return jsonify(ok=False, error="연결할 수 없어요"), 502
    return res.content, res.status_code, {"Content-Type": "application/json"}


@app.post("/present/api/run/<name>")
def present_run(name):
    if not re.fullmatch(r"[a-z_]{1,40}", name):
        abort(404)
    return _forward("POST", f"{app.config['PANEL_URL']}/api/run/{name}",
                    request.get_json(silent=True) or {})


@app.post("/present/api/network/<dong>")
def present_network(dong):
    if dong not in cx.LOBBY_PORTS:
        abort(404)
    blocked = bool((request.get_json(silent=True) or {}).get("blocked"))
    return _forward("POST", f"http://127.0.0.1:{cx.LOBBY_PORTS[dong]}/api/network",
                    {"blocked": blocked})


@app.get("/present/api/network")
def present_network_state():
    import requests
    state = {}
    for dong, port in cx.LOBBY_PORTS.items():
        try:
            state[dong] = bool(requests.get(f"http://127.0.0.1:{port}/api/state", timeout=1).json()
                               .get("blocked"))
        except (requests.RequestException, ValueError):
            state[dong] = None                       # 로비폰 꺼짐
    return jsonify(blocked=state)


# ---------------- 관리사무소 (발표자 화면의 관리사무소 시연이 쓴다) ----------------

@app.get("/api/office/overview")
def office_overview():
    now = clock.now()
    with db() as conn:
        invites = conn.execute("SELECT * FROM invites ORDER BY created DESC LIMIT 30").fetchall()
        parcels = conn.execute("SELECT * FROM parcels ORDER BY COALESCE(used_at, '') DESC, rowid DESC "
                               "LIMIT 30").fetchall()
    def window(inv):
        start, end = inv["start"].replace("T", " ")[5:], inv["end"]
        return f"{start} ~ {end[11:] if end[:10] == inv['start'][:10] else end.replace('T', ' ')[5:]}"
    return jsonify(
        invites=[{"id": i["id"], "dong": i["dong"], "ho": i["ho"], "guest": i["guest"] or "방문자", "window": window(i),
                  "status": invite_status(i, now)[0], "label": invite_status(i, now)[1]} for i in invites],
        parcels=[{"key": p["key"], "used_at": p["used_at"], "used_by": p["used_by"],
                  "revoked": bool(p["revoked"])} for p in parcels])


def visit_window(form, now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """입주민이 고른 방문 시간. 빠른 선택(1h/2h/today) 또는 직접 입력."""
    choice = form.get("duration", "custom")
    if choice in ("1h", "2h", "4h"):
        return now, now + dt.timedelta(hours=int(choice[0]))
    if choice == "today":
        return now, now.replace(hour=23, minute=59, second=0, microsecond=0)
    try:
        start, end = parse_local(form["start"]), parse_local(form["end"])
    except (KeyError, ValueError):
        abort(400, "시간 형식 오류")
    if end <= start:
        abort(400, "끝 시간이 시작 시간보다 빨라요")
    return start, end


def insert_invite(dong: str, ho: str, start: dt.datetime, end: dt.datetime, guest: str,
                  for_device: str | None = None) -> str:
    invite_id = secrets.token_urlsafe(9)
    with db() as conn:
        conn.execute(
            "INSERT INTO invites (id, dong, ho, start, end, created, guest, for_device) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (invite_id, dong, ho, start.isoformat(timespec="minutes"),
             end.isoformat(timespec="minutes"), now_text(), guest[:20] or None, for_device or None))
    return invite_id


def invite_status(inv, now: dt.datetime) -> tuple[str, str]:
    """(상태 코드, 입주민에게 보일 말)"""
    if inv["revoked"]:
        return "revoked", "취소함"
    if inv["left_at"]:
        return "left", f"{inv['left_at'][11:16]} 나감"
    if inv["used_at"]:
        return "entered", f"{inv['used_at'][11:16]} 입장"
    if now > parse_local(inv["end"]):
        return "expired", "기간 지남"
    if inv["device_pub"]:
        return "opened", "링크 열림"
    return "sent", "아직 안 열림"


@app.post("/invites")
def create_invite():
    """(호환용) 동·호를 폼으로 받아 초대를 만든다."""
    form = request.form
    start, end = visit_window(form, clock.now().replace(second=0, microsecond=0))
    invite_id = insert_invite(form.get("dong", "101").strip(), form.get("ho", "1203").strip(),
                              start, end, form.get("guest", "").strip())
    return redirect(url_for("show_invite", invite_id=invite_id))


@app.get("/invites/<invite_id>")
def show_invite(invite_id):
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
    if invite is None:
        abort(404)
    link = url_for("visitor_page", invite_id=invite_id, _external=True)
    return render_template("invite.html", invite=invite, link=reachable(link), role="admin")


def reachable(link: str) -> str:
    """Pi 화면에서 관리 화면을 열면 링크가 localhost로 만들어진다.
    방문자 폰에서 열 수 있게 Pi의 네트워크 주소로 바꾼다."""
    from urllib.parse import urlsplit, urlunsplit
    from apt_server.certs import preferred_ip
    parts = urlsplit(link)
    if parts.hostname in ("localhost", "127.0.0.1"):
        ip = preferred_ip()
        if ip:
            netloc = ip + (f":{parts.port}" if parts.port else "")
            return urlunsplit(parts._replace(netloc=netloc))
    return link


# ---------------- 입주민 화면 (폰) ----------------
# 시연에서는 로그인 대신 주소의 동·호로 세대를 정한다. 실제로는 입주민 앱 로그인.

def unit_or_404(dong: str, ho: str) -> tuple[str, str]:
    if not (dong.isdigit() and ho.isdigit() and len(dong) <= 4 and len(ho) <= 5):
        abort(404)
    return dong, ho


def unit_invites(dong: str, ho: str):
    with db() as conn:
        rows = conn.execute("SELECT * FROM invites WHERE dong = ? AND ho = ? "
                            "ORDER BY created DESC LIMIT 30", (dong, ho)).fetchall()
    now = clock.now()
    return [dict(row, status=invite_status(row, now)) for row in rows]


@app.get("/home")
def resident_default():
    return redirect(url_for("resident_home", dong="101", ho="1203"))


@app.get("/home/<dong>/<ho>")
def resident_home(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    now = clock.now()
    return render_template("resident.html", dong=dong, ho=ho, invites=unit_invites(dong, ho),
                           role="resident", role_detail=f"{dong}동 {ho}호", tab="invite",
                           default_start=now.strftime("%Y-%m-%dT%H:%M"),
                           default_end=(now + dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"))


@app.post("/home/<dong>/<ho>/invites")
def resident_create(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    start, end = visit_window(request.form, clock.now().replace(second=0, microsecond=0))
    # 이름을 적는 대신 지금 접속한 '초대받은 방문자' 폰을 고른다. 고른 폰에서만 링크를 열 수 있다.
    for_device = request.form.get("for_device", "").strip()[:40]
    guest = phone_label(for_device) if for_device else ""
    if for_device and not guest:
        for_device = ""                              # 목록에 없는 기기는 무시 (선택 안 함과 같게)
    invite_id = insert_invite(dong, ho, start, end, guest or request.form.get("guest", "").strip(), for_device)
    return redirect(url_for("resident_share", dong=dong, ho=ho, invite_id=invite_id))


@app.get("/api/visit/phones")
def visitor_phones():
    """입주민 초대 화면에서 고를 수 있는 '초대받은 방문자' 폰 (지금 접속한 것만)."""
    now = time.monotonic()
    with _presence_lock:
        phones = [{"device": d, "label": f"방문자 폰 {_phone_no[d]}", "kind": i["kind"], "no": _phone_no[d]}
                  for d, i in _presence.items()
                  if i["role"] == "visitor" and d in _phone_no and now - i["seen"] <= PRESENCE_SECONDS]
    return jsonify(phones=sorted(phones, key=lambda p: p["no"]))


def unit_invite_or_404(dong, ho, invite_id):
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ? AND dong = ? AND ho = ?",
                              (invite_id, dong, ho)).fetchone()
    if invite is None:
        abort(404)
    return invite


def share_text(invite, link: str) -> str:
    start, end = parse_local(invite["start"]), parse_local(invite["end"])
    when = f"{start:%m/%d %H:%M} ~ {end:%H:%M}" if start.date() == end.date() \
        else f"{start:%m/%d %H:%M} ~ {end:%m/%d %H:%M}"
    who = f"{honor(invite['guest'])}, " if invite["guest"] else ""
    return (f"{who}{invite['dong']}동 {invite['ho']}호 방문 초대예요.\n"
            f"방문 시간: {when}\n"
            f"아래 링크를 열면 공동현관용 QR이 나와요. 처음 연 폰에서만 쓸 수 있어요.\n{link}")


@app.get("/home/<dong>/<ho>/invites/<invite_id>")
def resident_share(dong, ho, invite_id):
    dong, ho = unit_or_404(dong, ho)
    invite = unit_invite_or_404(dong, ho, invite_id)
    link = reachable(url_for("visitor_page", invite_id=invite_id, _external=True))
    return render_template("resident_share.html", dong=dong, ho=ho, invite=invite, link=link,
                           role="resident", role_detail=f"{dong}동 {ho}호",
                           text=share_text(invite, link),
                           status=invite_status(invite, clock.now()))


@app.post("/home/<dong>/<ho>/invites/<invite_id>/cancel")
def resident_cancel(dong, ho, invite_id):
    dong, ho = unit_or_404(dong, ho)
    invite = unit_invite_or_404(dong, ho, invite_id)
    # 이미 들어온(나간) 방문은 취소하지 않는다: 안에 있는 방문자가 '나가기'를 못 하게 되고 기록이 사라진다.
    # 입장 직후 화면이 새로고침되기 전의 '취소' 버튼으로 눌러도 여기서 막는다.
    if invite_status(invite, clock.now())[0] in ("sent", "opened", "expired"):
        with db() as conn:
            conn.execute("UPDATE invites SET revoked = 1 WHERE id = ?", (invite_id,))
    return redirect(url_for("resident_home", dong=dong, ho=ho))


@app.get("/home/<dong>/<ho>/state")
def resident_state(dong, ho):
    """입주민 화면이 3초마다 확인: 상태가 바뀌면 새로고침, 입장하면 알림."""
    dong, ho = unit_or_404(dong, ho)
    items = [{"id": inv["id"], "status": inv["status"][0], "label": inv["status"][1],
              "guest": inv["guest"] or "방문자"} for inv in unit_invites(dong, ho)]
    return jsonify(items=items)


def revoke(company: str, invoice: str) -> str:
    key = f"{company.strip() or 'CJ'}:{invoice.strip()}"
    with db() as conn:
        conn.execute("INSERT INTO parcels (key, revoked) VALUES (?, 1) "
                     "ON CONFLICT(key) DO UPDATE SET revoked = 1", (key,))
    return key


@app.post("/api/parcels/revoke")
def revoke_parcel_api():
    data = request.get_json(silent=True) or {}
    if not str(data.get("invoice", "")).strip():
        return jsonify(ok=False, error="운송장번호를 넣어 주세요"), 400
    return jsonify(ok=True, key=revoke(str(data.get("company", "CJ")), str(data["invoice"])))


@app.post("/parcels/revoke")
def revoke_parcel():
    revoke(request.form.get("company", "CJ"), request.form.get("invoice", ""))
    return redirect(url_for("presenter_stage", mode="office"))


@app.get("/qr.png")
def qr_png():
    """문자열을 QR 이미지로. 방문자 페이지가 서명한 토큰을 그릴 때 쓴다."""
    data = request.args.get("d", "")
    if not data or len(data) > 512:
        abort(400)
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=8, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image().save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(buffer, mimetype="image/png")
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------------- 방문자 ----------------

@app.get("/v/<invite_id>")
def visitor_page(invite_id):
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
    if invite is None:
        abort(404)
    guest = invite["guest"] or "방문자"
    as_stranger = request.args.get("as") == "stranger"     # 미확인 방문자 폰이 넘겨받은 링크를 열 때
    return render_template("visitor.html", invite=invite, slot_seconds=SLOT_SECONDS,
                           role="stranger" if as_stranger else "visitor",
                           server_epoch=clock.time(),
                           role_detail=f"{guest} 초대 · {invite['dong']}동 {invite['ho']}호")


@app.get("/visit")
def visitor_inbox():
    return render_template("visit.html", role="visitor", role_detail="초대 고르는 중")


@app.get("/api/visit/open")
def open_invites():
    """시뮬레이션용 '받은 초대함': 아직 아무 폰도 열지 않은, 유효한 초대.
    입주민이 이 폰을 골라 보낸 초대(또는 아무 폰도 고르지 않은 초대)만 보인다.
    실제로는 입주민이 보낸 링크(카톡·문자)나 QR로 받는다."""
    now = clock.now()
    device = request.args.get("device", "")[:40]
    with db() as conn:
        rows = conn.execute("SELECT * FROM invites WHERE device_pub IS NULL AND revoked = 0 "
                            "AND used_at IS NULL AND (for_device IS NULL OR for_device = ?) "
                            "ORDER BY created DESC LIMIT 20", (device,)).fetchall()
    items = [{"id": r["id"], "guest": r["guest"] or "방문자", "dong": r["dong"], "ho": r["ho"],
              "start": r["start"], "end": r["end"]}
             for r in rows if now <= parse_local(r["end"])]
    return jsonify(items=items)


@app.post("/api/visit/known")
def known_invites():
    """방문자 폰이 기억하는 초대 중 아직 서버에 있는 것만 돌려준다.
    전체 초기화로 지워진 초대는 폰의 '이 폰에서 연 초대' 목록과 기기 키에서도 지우게 한다."""
    ids = (request.get_json(silent=True) or {}).get("ids") or []
    ids = [str(i) for i in ids if isinstance(i, str)][:50]
    if not ids:
        return jsonify(ids=[], status={})
    with db() as conn:
        rows = conn.execute(f"SELECT * FROM invites WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    now = clock.now()
    # 상태도 함께: 더 이상 쓸 수 없는 초대(방문 끝·기간 지남·취소)는 목록에서 흐리게 보여 준다
    status = {r["id"]: dict(zip(("code", "label"), invite_status(r, now))) for r in rows}
    return jsonify(ids=[r["id"] for r in rows], status=status)


# ---------------- 미확인 방문자 (시연용) ----------------
# 초대를 받지 않은 사람이 넘겨받은 링크나 캡처한 QR로 들어오려는 장면을 실제 폰으로 보여 준다.
# 방문자·택배기사 폰은 화면에 띄운 QR을 여기에 알리고, 미확인 방문자 폰은 그걸 '캡처'한다.
# (실제로는 어깨 너머로 찍거나 캡처 사진을 넘겨받는 상황. 서버 메모리에만 잠깐 두고 초기화하면 지운다.)

@app.get("/stranger")
def stranger_page():
    return render_template("stranger.html", role="stranger", role_detail="초대 없음")


@app.post("/api/demo/showing")
def demo_showing():
    """방문자·택배기사 폰: 지금 화면에 띄운 QR을 알린다."""
    data = request.get_json(silent=True) or {}
    device, token, kind = str(data.get("device", ""))[:40], str(data.get("token", ""))[:2000], data.get("kind")
    if not device or not token or kind not in ("visitor", "courier"):
        return jsonify(ok=False), 400
    label = phone_label(device) if kind == "visitor" else "택배기사 폰"
    with _presence_lock:
        _captures[device] = {"kind": kind, "label": label or "방문자 폰", "token": token,
                             "what": str(data.get("what", ""))[:40], "seen": time.monotonic()}
    return jsonify(ok=True)


@app.get("/api/demo/showing")
def demo_showing_list():
    """미확인 방문자 폰: 지금 다른 폰 화면에 떠 있는 QR 목록 (캡처할 수 있는 것)."""
    now = time.monotonic()
    with _presence_lock:
        for d, c in list(_captures.items()):
            if now - c["seen"] > CAPTURE_SECONDS:
                del _captures[d]
        items = [{k: c[k] for k in ("kind", "label", "token", "what")} for c in _captures.values()]
    return jsonify(items=sorted(items, key=lambda c: (c["kind"] != "visitor", c["label"])))


@app.get("/api/demo/links")
def demo_links():
    """미확인 방문자 폰: 넘겨받을 수 있는 초대 링크 (아직 유효한 초대)."""
    now = clock.now()
    with db() as conn:
        rows = conn.execute("SELECT * FROM invites WHERE revoked = 0 AND used_at IS NULL "
                            "ORDER BY created DESC LIMIT 10").fetchall()
    return jsonify(items=[{"id": r["id"], "guest": r["guest"] or "방문자", "dong": r["dong"], "ho": r["ho"],
                           "opened": bool(r["device_pub"])}
                          for r in rows if now <= parse_local(r["end"])])


# ---------------- 택배기사 단말 ----------------
# 단말 화면은 이 주소로 열지만, QR 서명은 택배사 서버(별도 프로그램, 개인키 보관)가 한다.
# 시연에서 기기들이 주소 하나만 알면 되도록 단지 서버가 요청을 그대로 넘겨 준다.

@app.get("/courier")
def courier_page():
    return render_template("courier.html", role="courier", role_detail="CJ 택배 기사", real_dong=cx.REAL_DONG)


# ---------------- 쇼핑몰 · 배송 일정 ----------------
# 쇼핑몰은 실제로는 다른 회사. 시연에서는 입주민 화면 안의 '쇼핑' 탭으로 두고,
# 주문은 택배사 서버(:7000)로 보낸다. 배송 일정은 택배사 서버가 가진다.

SHOP_NAME = "쇼핑몰"
SHOP_ITEMS = [
    {"id": "water", "name": "생수 2L × 6병", "price": 6900, "color": "#DBEAFE", "mark": "水"},
    {"id": "tissue", "name": "두루마리 휴지 30롤", "price": 15900, "color": "#F1EFEA", "mark": "휴"},
    {"id": "ramen", "name": "라면 5개입", "price": 4500, "color": "#FDE68A", "mark": "면"},
    {"id": "detergent", "name": "세탁세제 3L", "price": 12900, "color": "#DCFCE7", "mark": "세"},
    {"id": "coffee", "name": "원두커피 500g", "price": 18000, "color": "#E7D3C1", "mark": "커"},
    {"id": "catfood", "name": "고양이 사료 2kg", "price": 21000, "color": "#FCE7F3", "mark": "냥"},
]
STATUS_LABELS = {"scheduled": "배송 예정", "issued": "배송 출발", "passed": "공동현관 통과",
                 "cancelled": "취소됨"}


def courier_call(method: str, path: str, **kwargs):
    """택배사 서버 호출. 연결이 안 되면 None."""
    import requests
    try:
        res = requests.request(method, f"{app.config['COURIER_URL']}{path}", timeout=3, **kwargs)
        return res.json(), res.status_code
    except (requests.RequestException, ValueError):
        return None, 502


OFF_SCHEDULE_HOURS = 2      # 예정 시간과 실제 공동현관 통과가 이만큼 어긋나면 '예정 외 출입' 표시 (막지는 않음)


def off_schedule(d: dict, used_at: str | None) -> bool:
    """예정 시간(안내)과 실제 출입이 크게 어긋났나. 예정은 규칙이 아니라서 기록에 표시만 한다."""
    if not used_at:
        return False
    try:
        start, end = (dt.datetime.fromisoformat(f"{d['date']}T{t}") for t in d["window"].split("-"))
        used = dt.datetime.fromisoformat(used_at)
    except (KeyError, ValueError):
        return False
    margin = dt.timedelta(hours=OFF_SCHEDULE_HOURS)
    return not (start - margin <= used <= end + margin)


def merged_schedule(**params) -> tuple[list[dict], list[str]] | tuple[None, None]:
    """택배사 배송 일정 + 단지 서버가 아는 것(공동현관 통과·폐기). (일정, 시간창 목록)"""
    data, _ = courier_call("GET", "/api/schedule", params=params)
    if data is None:
        return None, None
    keys = [f"{d['company']}:{d['invoice']}" for d in data["items"]]
    used = {}
    if keys:
        with db() as conn:
            marks = ",".join("?" * len(keys))
            for row in conn.execute(f"SELECT * FROM parcels WHERE key IN ({marks})", keys):
                used[row["key"]] = row
    # 실내 배송(세대 도어락) 대상: 입주민이 동의한 세대 (모형 현관은 찍은 QR의 세대). 도어락 단계는 세대 모듈 사건으로 안다
    door, door_reuse = {}, {}
    invoices = [d["invoice"] for d in data["items"]]
    if invoices:
        with db() as conn:
            marks = ",".join("?" * len(invoices))
            for ev in conn.execute(f"SELECT kind, text, invoice FROM home_events WHERE invoice IN ({marks}) "
                                   "AND kind IN ('unlock', 'done', 'rejected') ORDER BY id", invoices):
                if ev["kind"] == "rejected":       # 도어락에서 이미 쓴 QR을 다시 찍음
                    if "이미 쓴" in ev["text"]:
                        door_reuse[ev["invoice"]] = door_reuse.get(ev["invoice"], 0) + 1
                    continue
                door[ev["invoice"]] = "done" if ev["kind"] == "done" else door.get(ev["invoice"], "unlocked")
    items = []
    for d in data["items"]:
        row = used.get(f"{d['company']}:{d['invoice']}")
        state = d["status"]
        if state != "cancelled" and row is not None and row["revoked"]:
            state = "cancelled"
        elif state != "cancelled" and row is not None and row["used_at"]:
            state = "passed"
        items.append({**d, "state": state, "label": STATUS_LABELS[state],
                      "passed_at": (row["used_at"] or "")[11:16] if row is not None else "",
                      "passed_by": (row["used_by"] or "") if row is not None else "",
                      "inner": home_consent(d["dong"], d["ho"]),      # 모든 세대: 입주민이 실내 배송에 동의했으면
                      "door": door.get(d["invoice"], ""),          # "" / unlocked(도어락 열림) / done(배송 완료)
                      # 캡처본 등으로 이미 쓴 QR을 다시 찍은 횟수 (공동현관 + 도어락)
                      "reused": (row["reuse_count"] if row is not None else 0) + door_reuse.get(d["invoice"], 0),
                      "off_schedule": off_schedule(d, row["used_at"] if row is not None else None)})
    return items, data.get("windows", [])


def delivery_dates(now: dt.datetime) -> list[dict]:
    names = ["오늘", "내일", "모레"]
    return [{"date": (now.date() + dt.timedelta(days=i)).isoformat(),
             "label": f"{names[i]} {(now.date() + dt.timedelta(days=i)):%m/%d}"} for i in range(3)]


@app.get("/home/<dong>/<ho>/shop")
def resident_shop(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    return render_template("resident_shop.html", dong=dong, ho=ho, items=SHOP_ITEMS, shop=SHOP_NAME,
                           dates=delivery_dates(clock.now()), role="resident",
                           role_detail=f"{dong}동 {ho}호", tab="shop")


@app.post("/home/<dong>/<ho>/shop/order")
def resident_order(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    data = request.get_json(silent=True) or {}
    item = next((i for i in SHOP_ITEMS if i["id"] == data.get("item")), None)
    if item is None:
        return jsonify(ok=False, error="없는 상품이에요"), 400
    result, status = courier_call("POST", "/api/orders", json={
        "shop": SHOP_NAME, "item": item["name"], "dong": dong, "ho": ho, "date": data.get("date")})
    if result is None:
        return jsonify(ok=False, error="택배사 서버에 연결할 수 없어요"), 502
    if status != 200:
        return jsonify(ok=False, error=result.get("error", "주문 실패")), status
    return jsonify(ok=True, delivery=result)


@app.get("/home/<dong>/<ho>/parcels")
def resident_parcels(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    return render_template("resident_parcels.html", dong=dong, ho=ho, role="resident",
                           role_detail=f"{dong}동 {ho}호", tab="parcels")


@app.get("/home/<dong>/<ho>/parcels.json")
def resident_parcels_json(dong, ho):
    dong, ho = unit_or_404(dong, ho)
    items, _ = merged_schedule(dong=dong, ho=ho)
    if items is None:
        return jsonify(ok=False, error="택배사 서버에 연결할 수 없어요"), 502
    return jsonify(ok=True, items=sorted(items, key=lambda d: d["created"], reverse=True))


@app.post("/home/<dong>/<ho>/parcels/<invoice>/cancel")
def resident_cancel_order(dong, ho, invoice):
    """주문 취소 → 택배사가 배송 취소 → 단지 서버에서 그 택배 QR 폐기 (계획서: 배송 변경·취소 즉시 반영)."""
    dong, ho = unit_or_404(dong, ho)
    items, _ = merged_schedule(dong=dong, ho=ho)
    if items is None:
        return jsonify(ok=False, error="택배사 서버에 연결할 수 없어요"), 502
    d = next((i for i in items if i["invoice"] == invoice), None)
    if d is None:
        abort(404)
    if d["state"] == "passed":
        return jsonify(ok=False, error="이미 공동현관을 통과한 택배예요"), 409
    if d["state"] != "cancelled":
        result, status = courier_call("POST", f"/api/deliveries/{invoice}/cancel")
        if result is None or status != 200:
            return jsonify(ok=False, error="택배사에서 취소하지 못했어요"), 502
        revoke(d["company"], invoice)
    return jsonify(ok=True)


@app.get("/api/courier/schedule")
def courier_schedule():
    """택배사 서버 시연 화면: 배송 일정표."""
    date = request.args.get("date", "")
    if date == "today":                              # 폰 시계가 아니라 Pi(서버) 시계 기준
        date = clock.today().isoformat()
    items, windows = merged_schedule(date=date)
    if items is None:
        return jsonify(ok=False, error="택배사 서버에 연결할 수 없어요"), 502
    return jsonify(ok=True, items=items, windows=windows, now=clock.now().strftime("%H:%M"),
                   today=clock.today().isoformat(), clock_set=clock.is_set())


@app.route("/courier/api/<path:path>", methods=["GET", "POST"])
def courier_proxy(path):
    import requests
    if path not in ("issue", "deliveries", "health") and not re.fullmatch(r"deliveries/\d{10}/qr", path):
        abort(404)
    try:
        res = requests.request(request.method, f"{app.config['COURIER_URL']}/api/{path}",
                               json=request.get_json(silent=True), timeout=3)
    except requests.RequestException:
        return jsonify(error="택배사 서버에 연결할 수 없어요"), 502
    return res.content, res.status_code, {"Content-Type": "application/json"}


@app.post("/api/visitor/<invite_id>/register")
def register_device(invite_id):
    """처음 연 기기의 공개키를 묶는다. 이후 다른 기기는 거부."""
    data = request.get_json(silent=True) or {}
    pub = data.get("pub", "")
    try:
        load_device_key(pub)
    except Exception:
        return jsonify(ok=False, reason="공개키 형식 오류"), 400
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
        if invite is None:
            return jsonify(ok=False, reason="없는 초대"), 404
        if invite["revoked"]:
            return jsonify(ok=False, reason="입주민이 취소한 초대예요"), 410
        if invite["device_pub"] and invite["device_pub"] != pub:
            return jsonify(ok=False, reason="이 링크는 이미 다른 기기에서 열렸어요"), 409
        if invite["for_device"] and invite["for_device"] != str(data.get("device", "")):
            return jsonify(ok=False, reason="입주민이 다른 폰 앞으로 보낸 초대예요"), 403
        if not invite["device_pub"]:
            conn.execute("UPDATE invites SET device_pub = ?, device_bound_at = ? WHERE id = ?",
                         (pub, now_text(), invite_id))
    return jsonify(ok=True)


@app.get("/api/visitor/<invite_id>/status")
def visitor_status(invite_id):
    """방문자 폰이 3초마다 묻는다: 들어갔으면 QR 대신 '방문 중', 나갔으면 '방문 끝'."""
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
    if invite is None:
        return jsonify(status="gone"), 404
    code, label = invite_status(invite, clock.now())
    return jsonify(status=code, label=label, entered_at=(invite["used_at"] or "")[11:16],
                   left_at=(invite["left_at"] or "")[11:16])


@app.post("/api/visitor/<invite_id>/leave")
def visitor_leave(invite_id):
    """방문자 폰의 '나가기'. 지금 화면의 QR(이 폰의 키로 서명)로 이 폰이 맞는지 확인한다."""
    token = str((request.get_json(silent=True) or {}).get("token", ""))
    try:
        token_id, slot, signature = parse_visitor_token(token)
    except TokenError as error:
        return jsonify(ok=False, reason=error.reason), 400
    now = clock.now()
    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
        if invite is None or token_id != invite_id:
            return jsonify(ok=False, reason="없는 초대"), 404
        if not invite["device_pub"] or abs(current_slot(now.timestamp()) - slot) > SLOT_TOLERANCE \
                or not verify_device_signature(invite["device_pub"], invite_id, slot, signature):
            return jsonify(ok=False, reason="이 초대를 연 폰에서만 나갈 수 있어요"), 403
        if not invite["used_at"]:
            return jsonify(ok=False, reason="아직 공동현관으로 들어가지 않았어요"), 409
        if not invite["left_at"]:
            left_at = now_text()
            conn.execute("UPDATE invites SET left_at = ? WHERE id = ?", (left_at, invite_id))
            conn.execute("INSERT INTO access_log (ts, lobby, kind, allowed, reason, detail) VALUES (?, ?, 'visitor', 1, ?, ?)",
                         (left_at, cx.lobby_name(invite["dong"]), "방문 끝 (나감)",
                          f"{invite['dong']}동 {invite['ho']}호 방문"))
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
    return jsonify(ok=True, left_at=invite["left_at"][11:16])


@app.post("/api/visitor/verify")
def verify_visitor():
    data = request.get_json(silent=True) or {}
    token = data.get("token", "")
    lobby_dong = str(data.get("lobby_dong", ""))
    lobby_id = str(data.get("lobby_id", "?"))
    now = clock.now()

    def reject(reason):
        return jsonify(allowed=False, reason=reason)

    try:
        invite_id, slot, signature = parse_visitor_token(token)
    except TokenError as error:
        return reject(error.reason)

    with db() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
        if invite is None:
            return reject("없는 초대")
        if invite["revoked"]:
            return reject("취소된 초대")
        if not invite["device_pub"]:
            return reject("기기가 등록되지 않은 링크")
        if abs(current_slot(now.timestamp()) - slot) > SLOT_TOLERANCE:
            return reject("만료된 QR (캡처 의심)")
        if not verify_device_signature(invite["device_pub"], invite_id, slot, signature):
            return reject("등록되지 않은 기기의 QR")
        if lobby_dong and invite["dong"] != lobby_dong:
            return reject(f"다른 동({invite['dong']}동) 방문")
        if not (parse_local(invite["start"]) <= now <= parse_local(invite["end"])):
            return reject("방문 시간이 아님")
        if invite["used_at"]:
            return reject("이미 사용된 초대")
        conn.execute("UPDATE invites SET used_at = ?, used_by = ? WHERE id = ?",
                     (now_text(), lobby_id, invite_id))
    return jsonify(allowed=True, reason="방문자 QR 확인",
                   invite={"dong": invite["dong"], "ho": invite["ho"]})


# ---------------- 택배 ----------------

@app.post("/api/parcel/use")
def use_parcel():
    """서명 검증은 로비폰이 이미 했다. 서버는 단지 전체 1회 사용과 폐기만 본다."""
    data = request.get_json(silent=True) or {}
    key = str(data.get("key", ""))
    lobby_id = str(data.get("lobby_id", "?"))
    if not key:
        return jsonify(allowed=False, reason="요청 오류"), 400
    with db() as conn:
        row = conn.execute("SELECT * FROM parcels WHERE key = ?", (key,)).fetchone()
        if row and row["revoked"]:
            return jsonify(allowed=False, reason="폐기된 택배 QR")
        if row and row["used_at"]:
            conn.execute("UPDATE parcels SET reuse_count = reuse_count + 1 WHERE key = ?", (key,))
            return jsonify(allowed=False, reason=f"이미 사용된 QR ({row['used_by']})")
        conn.execute("INSERT INTO parcels (key, used_at, used_by) VALUES (?, ?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET used_at = excluded.used_at, "
                     "used_by = excluded.used_by", (key, now_text(), lobby_id))
    return jsonify(allowed=True, reason="택배 QR 확인")


@app.post("/api/parcel/sync")
def sync_parcels():
    """오프라인 기록 올리기. 이미 다른 곳에서 쓰인 키는 중복으로 알려 준다."""
    data = request.get_json(silent=True) or {}
    duplicates = []
    with db() as conn:
        for item in data.get("items", []):
            key, ts, lobby_id = item.get("key"), item.get("ts"), item.get("lobby_id", "?")
            if not key:
                continue
            row = conn.execute("SELECT * FROM parcels WHERE key = ?", (key,)).fetchone()
            if row and (row["used_at"] or row["revoked"]):
                duplicates.append(key)
                conn.execute("UPDATE parcels SET reuse_count = reuse_count + 1 WHERE key = ?", (key,))
                conn.execute(
                    "INSERT INTO access_log (ts, lobby, kind, allowed, reason, detail) "
                    "VALUES (?, ?, 'parcel', 0, ?, ?)",
                    (now_text(), lobby_id, "중복 사용 경고 (오프라인 중 사용)", key))
            else:
                conn.execute("INSERT INTO parcels (key, used_at, used_by) VALUES (?, ?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET used_at = excluded.used_at, "
                             "used_by = excluded.used_by", (key, ts, lobby_id))
    return jsonify(ok=True, duplicates=duplicates)


@app.post("/api/parcel/reuse")
def report_parcel_reuse():
    """로비폰이 '이미 사용된 QR'을 스스로 막았을 때. 사용 여부는 바꾸지 않고 재사용 시도 횟수만 센다."""
    key = str((request.get_json(silent=True) or {}).get("key", ""))
    if not key:
        return jsonify(ok=False), 400
    with db() as conn:
        conn.execute("INSERT INTO parcels (key, reuse_count) VALUES (?, 1) "
                     "ON CONFLICT(key) DO UPDATE SET reuse_count = reuse_count + 1", (key,))
    return jsonify(ok=True)


@app.post("/api/log")
def add_log():
    data = request.get_json(silent=True) or {}
    with db() as conn:
        conn.execute(
            "INSERT INTO access_log (ts, lobby, kind, allowed, reason, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (data.get("ts") or now_text(), str(data.get("lobby_id", "?")),
             str(data.get("kind", "unknown")), int(bool(data.get("allowed"))),
             str(data.get("reason", "")), str(data.get("detail", ""))[:300]))
    return jsonify(ok=True)


@app.get("/api/health")
def health():
    return jsonify(ok=True)


def main() -> None:
    import logging
    from apt_server.certs import CERT_PATH, KEY_PATH, ensure_cert
    ensure_cert()
    import flask.cli
    flask.cli.show_server_banner = lambda *args, **kwargs: None    # "Serving Flask app" 줄 숨기기
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print("단지 서버 시작: https://localhost:5000  (다른 기기: https://<Pi 주소>:5000)")
    app.run(host="0.0.0.0", port=5000, ssl_context=(str(CERT_PATH), str(KEY_PATH)), threaded=True)


if __name__ == "__main__":
    main()
