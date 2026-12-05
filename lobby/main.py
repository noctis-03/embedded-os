"""로비폰 메인 프로그램.

    python3 -m lobby.main                          # 카메라로 QR 읽기 + 부품 제어
    python3 -m lobby.main --no-gpio                # 부품 없이 화면 출력만
    python3 -m lobby.main --input stdin --no-gpio  # 카메라 없이: QR 문자열을 붙여 넣어 테스트
    python3 -m lobby.main --input web --no-gpio    # 카메라 없이: 테스트 패널(run.py)에서 QR 보내기
    python3 -m lobby.main --dong 102 --input web --no-gpio   # 102동 가상 로비폰 (포트 8001)

판정 규칙
  택배 QR  : 서명 → 동·날짜·시간창 → 로컬 1회 사용 → (서버 연결 시) 단지 전체 1회 사용·폐기
             서버가 꺼져 있으면 오프라인으로 허용하고, 연결이 돌아오면 서버에 동기화한다.
  방문자 QR: 단지 서버에 확인 (시간 슬롯·기기 서명·방문 시간·1회 사용). 서버가 꺼져 있으면 거부.
"""
import argparse
import datetime as dt
import queue
import sys
import threading
import time

from common import clock
from common.tokens import (
    PARCEL_PREFIX,
    TokenError,
    check_parcel_rules,
    load_trusted_keys,
    parcel_key,
    parcel_validity,
    parse_and_verify_parcel,
)
from common.visitor_token import VISITOR_PREFIX
from lobby import config
from lobby.hardware import Hardware
from lobby.messages import friendly
from lobby.server_client import AptClient, ServerDown
from lobby.store import Store
from lobby.ui_state import UIState


def make_client() -> AptClient:
    return AptClient(config.APT_SERVER_URL, config.LOBBY_ID, config.LOBBY_DONG,
                     config.SERVER_TIMEOUT_SECONDS, virtual=config.VIRTUAL)


def use_dong(dong: str) -> None:
    """이 프로그램을 다른 동의 로비폰으로 쓴다 (이름·화면 포트·기록 파일이 동별로 바뀐다)."""
    from common.complex import LOBBY_PORTS, REAL_DONG, lobby_name
    if dong not in LOBBY_PORTS:
        sys.exit(f"없는 동이에요: {dong} (가능: {', '.join(LOBBY_PORTS)})")
    config.LOBBY_DONG = dong
    config.LOBBY_ID = lobby_name(dong)
    config.WEB_PORT = LOBBY_PORTS[dong]
    config.VIRTUAL = dong != REAL_DONG
    if dong != REAL_DONG:
        config.DB_PATH = config.HERE / "data" / f"lobby-{dong}.db"


class Lobby:
    def __init__(self, store: Store, client: AptClient, trusted_keys: dict, hardware=None,
                 wake: threading.Event | None = None, ui: UIState | None = None):
        self.store = store
        self.client = client
        self.trusted_keys = trusted_keys
        self.hardware = hardware
        self.wake = wake          # 판정 직후 동기화 스레드를 깨워 기록을 바로 서버로 보낸다
        self.ui = ui              # 로비폰 화면 상태 (없으면 화면 없이 동작)
        self.last_steps = []      # 마지막 판정의 단계별 결과 (화면 체크리스트)

    # ----- 판정 -----
    def decide(self, text: str, now: dt.datetime):
        """(허용 여부, 종류, 사유, 안내 문구). 단계별 결과는 self.last_steps"""
        self.last_steps = []
        if text.startswith(PARCEL_PREFIX):
            return self._decide_parcel(text, now)
        if text.startswith(VISITOR_PREFIX):
            return self._decide_visitor(text)
        return False, "unknown", "알 수 없는 QR", ""

    def _decide_parcel(self, text, now):
        # 화면에 보여 줄 판정 단계 (실제 결과로 채운다). state: ok · no · pause · skip
        steps = [{"name": "택배사 서명", "state": "skip", "detail": ""},
                 {"name": "동·유효시간", "state": "skip", "detail": ""},
                 {"name": "이 로비폰 기록", "state": "skip", "detail": ""},
                 {"name": "단지 서버", "state": "skip", "detail": ""}]
        self.last_steps = steps

        def mark(i, state, detail):
            steps[i].update(state=state, detail=detail)

        try:
            payload = parse_and_verify_parcel(text, self.trusted_keys)
        except TokenError as error:
            mark(0, "no", error.reason)
            return False, "parcel", error.reason, ""
        mark(0, "ok", f"{payload.get('c')} 공개키로 확인 · 이 기기 안에서")
        try:
            check_parcel_rules(payload, now, config.LOBBY_DONG)
        except TokenError as error:
            mark(1, "no", error.reason)
            return False, "parcel", error.reason, ""
        nbf, exp = parcel_validity(payload)       # QR 안의 유일한 시간 규칙: 받은 순간 ~ N분
        left = max(0, int((exp - now).total_seconds()))
        mark(1, "ok", f"{payload['d']}동 · {nbf:%H:%M:%S}–{exp:%H:%M:%S} · "
                      + (f"{left // 60}분 {left % 60:02d}초 남음" if left else "만료 직전 (시계 오차 허용)"))
        key = parcel_key(payload)
        label = f"{payload['d']}동 {payload['h']}호 택배"
        if self.store.is_used(key):
            mark(2, "no", "이미 사용된 QR (재사용 차단)")
            try:      # 판정은 로비폰이 이미 했다. 서버에는 '재사용 시도'만 알린다 (택배사 서버 시연 화면의 빨간 표시)
                self.client.report_reuse(key)
            except ServerDown:
                pass
            return False, "parcel", "이미 사용된 QR", label
        mark(2, "ok", "처음 사용")
        try:
            result = self.client.use_parcel(key)
        except ServerDown:
            self.store.mark_used(key)
            self.store.add_pending(key)
            mark(3, "pause", "연결 끊김 · 연결되면 맞춰 봐요 (그래도 열림)")
            return True, "parcel", "택배 QR 확인 (오프라인)", label
        self.store.mark_used(key)
        if not result.get("allowed"):
            reason = result.get("reason", "서버 거부")
            mark(3, "no", reason)
            return False, "parcel", reason, label
        mark(3, "ok", "단지 전체 1회 · 폐기 아님")
        return True, "parcel", "택배 QR 확인 (온라인)", label

    def _decide_visitor(self, text):
        steps = [{"name": "단지 서버", "state": "skip", "detail": ""},
                 {"name": "방문자 폰 서명 · 초대", "state": "skip", "detail": ""}]
        self.last_steps = steps
        try:
            result = self.client.verify_visitor(text)
        except ServerDown:
            steps[0].update(state="no", detail="연결 끊김 · 방문자 QR은 서버에서만 확인돼요")
            return False, "visitor", "서버 연결 안 됨 (방문자 QR은 온라인 확인 필요)", ""
        steps[0].update(state="ok", detail="연결됨")
        steps[1].update(state="ok" if result.get("allowed") else "no", detail=result.get("reason", ""))
        invite = result.get("invite") or {}
        label = f"{invite.get('dong', '?')}동 {invite.get('ho', '?')}호 방문" if invite else ""
        return bool(result.get("allowed")), "visitor", result.get("reason", ""), label

    # ----- 처리 -----
    def handle(self, text: str, decode_seconds: float = 0.0):
        started = time.monotonic()
        if self.ui:
            self.ui.update(status="checking", steps=[], kind="")
        if self.hardware:
            self.hardware.processing()
        allowed, kind, reason, label = self.decide(text, clock.now())
        steps = [dict(step) for step in self.last_steps]
        if self.ui:      # 확인 중 화면에서 단계가 하나씩 채워진다
            self.ui.update(steps=steps, kind=kind, step_seconds=config.STEP_SECONDS)
        title, explain = friendly(reason, allowed, config.LOBBY_DONG)
        self.store.log(kind, allowed, reason, label or text[:60])
        if self.wake:
            self.wake.set()
        print(f"[{clock.now():%H:%M:%S}] {'허용' if allowed else '거부'} - {reason}"
              + (f" | {label}" if label else "")
              + (f" (인식 {decode_seconds:.2f}초)" if decode_seconds else ""))
        show_seconds = config.DOOR_OPEN_SECONDS if allowed else config.DENIED_SHOW_SECONDS
        if self.ui:
            reveal = config.CHECKING_MIN_SECONDS + config.STEP_SECONDS * len(steps)
            time.sleep(max(0.0, reveal - (time.monotonic() - started)))
            self.ui.update(status="allowed" if allowed else "denied", kind=kind, title=title,
                           explain=explain, label=label, reason=reason,
                           until=clock.time() + show_seconds, duration=show_seconds)
        shown_at = time.monotonic()
        if self.hardware:
            if allowed:
                self.hardware.show(title, label)
                self.hardware.allow(config.DOOR_OPEN_SECONDS)
            else:
                self.hardware.show(title, explain or reason)
                self.hardware.reject()
        if self.ui:
            time.sleep(max(0.0, show_seconds - (time.monotonic() - shown_at)))
            self.ui.update(status="idle")
        return allowed, reason


def sync_once(store: Store, client: AptClient) -> int:
    """오프라인 동안 허용한 택배 QR과 서버에 못 보낸 출입 기록을 올린다.
    올린 택배 QR 건수를 돌려준다 (서버가 꺼져 있으면 0)."""
    uploaded = 0
    items = store.pending()
    if items:
        try:
            result = client.sync_parcels([{**item, "lobby_id": client.lobby_id} for item in items])
        except ServerDown:
            return 0
        store.clear_pending([item["key"] for item in items])
        uploaded = len(items)
        print(f"[동기화] 오프라인 택배 기록 {uploaded}건을 서버에 올렸어요")
        for key in result.get("duplicates", []):
            print(f"[경고] 중복 사용 발견: {key} (오프라인 동안 다른 곳에서도 쓰였거나 폐기된 QR)")
            # 서버도 같은 경고를 기록하므로, 로컬 기록은 '보낸 것'으로 둔다
            store.log("parcel", False, "중복 사용 경고 (오프라인 중 사용)", key, synced=True)
    sent = []
    try:
        for log_id, ts, kind, allowed, reason, detail in store.unsynced_logs():
            client.log(kind, bool(allowed), reason, detail, ts)
            sent.append(log_id)
    except ServerDown:
        pass
    store.mark_logs_synced(sent)
    return uploaded


def sync_loop(stop: threading.Event, wake: threading.Event) -> None:
    """주기적으로 서버 연결을 확인하고 (화면의 온라인 표시), 밀린 기록을 올린다."""
    store, client = Store(config.DB_PATH), make_client()      # 스레드 전용 연결
    while not stop.is_set():
        wake.wait(config.SYNC_INTERVAL_SECONDS)
        wake.clear()
        if not stop.is_set() and client.health():
            sync_once(store, client)


def stdin_codes():
    print("QR 문자열을 붙여 넣고 Enter (종료: Ctrl+C)")
    for line in sys.stdin:
        text = line.strip()
        if text:
            yield text, 0.0


def camera_to_queue(codes, target: queue.Queue) -> None:
    """카메라에서 읽은 QR을 큐에 넣는다. 같은 QR은 카메라 앞에 있는 동안 한 번만."""
    from common.remote_camera import dedupe
    try:
        for text, decode_seconds in dedupe(codes, config.SAME_QR_IGNORE_SECONDS):
            target.put((text, decode_seconds))
    except Exception as error:      # 카메라 연결 문제 등
        print(f"[카메라] 오류로 멈췄어요: {error}")


def pi_camera_found() -> bool:
    """Pi 카메라(CSI)가 연결돼 인식되는지. 안 되면 발표자 iPad 카메라로 대신한다."""
    try:
        from picamera2 import Picamera2
        return bool(Picamera2.global_camera_info())
    except Exception:
        return False


def presence_loop(ui: UIState, hardware) -> None:
    """PIR로 로비폰 화면 깨우기: 사람이 다가오면 안내 화면, 없으면 어둡게. PIR이 없으면 아무것도 안 한다.

    화면에 남은 시간을 보여 주도록, 감지가 끝난 순간 '어두워질 시각'(presence_until)을 한 번 정해 보낸다.
    """
    from lobby.hardware import PresenceHold
    hold = PresenceHold(config.PRESENCE_HOLD_SECONDS)
    ui.update(presence_hold=config.PRESENCE_HOLD_SECONDS)
    was_motion, until = False, 0.0
    while True:
        motion = hardware.motion()
        if motion is None:
            return
        present = hold.update(motion, time.monotonic())
        if motion:
            until = 0.0                                          # 감지 중: 타이머 가득
        elif was_motion:
            until = round(clock.time() + config.PRESENCE_HOLD_SECONDS, 2)   # 방금 감지가 끝남: 카운트다운 시작
        was_motion = motion
        ui.update(presence=present, presence_motion=motion, presence_until=until if present else 0.0)
        time.sleep(0.2)


def camera_status_loop(ui: UIState, inbox, pi_camera: bool) -> None:
    """로비폰 화면의 카메라 표시: iPad 영상이 들어오는 중이면 iPad, 아니면 Pi 카메라 (없으면 대기)."""
    while True:
        if inbox.live():
            ui.update(camera=True, camera_src="ipad")
        else:
            ui.update(camera=pi_camera, camera_src="pi" if pi_camera else "")
        time.sleep(0.5)


def queue_codes(source: queue.Queue):
    while True:
        yield source.get()


def main() -> None:
    parser = argparse.ArgumentParser(description="로비폰")
    parser.add_argument("--no-gpio", action="store_true", help="부품 없이 화면 출력만")
    parser.add_argument("--input", choices=["camera", "stdin", "web"], default="camera",
                        help="QR 입력: camera(기본) / stdin(붙여 넣기) / web(테스트 패널만)")
    parser.add_argument("--sim-scan", action="store_true",
                        help="카메라와 함께 테스트 패널 입력(/api/scan)도 받기")
    parser.add_argument("--camera", choices=["picamera2", "usb"], help="카메라 종류 덮어쓰기")
    parser.add_argument("--no-web", action="store_true", help="로비폰 화면(웹) 끄기")
    parser.add_argument("--dong", help="이 로비폰의 동 (기본 101). 102·103은 가상 로비폰")
    args = parser.parse_args()
    if args.dong:
        use_dong(args.dong)
    if args.no_gpio:
        config.USE_GPIO = False

    trusted_keys = load_trusted_keys(config.TRUSTED_KEYS_DIR)
    print(f"허용 택배사: {', '.join(trusted_keys) or '없음 (python3 -m courier_server.keygen CJ)'}")
    if args.input == "web" and args.no_web:
        sys.exit("--input web 은 로비폰 화면(웹)이 필요해요 (--no-web 빼기)")
    scan_queue = queue.Queue() if args.input != "stdin" else None
    ui = None
    inbox = None
    if not args.no_web:
        from lobby import web
        ui = UIState(config.LOBBY_ID)
        AptClient.on_status = lambda online: ui.update(online=online and not AptClient.blocked)
        sim = scan_queue if (args.input == "web" or args.sim_scan) else None
        # 실제 기기(101동)는 발표자 iPad 카메라 프레임도 받는다 (Pi 카메라를 고치기 전까지 대체 카메라)
        if not config.VIRTUAL and args.input != "stdin":
            from common.remote_camera import FrameInbox
            inbox = FrameInbox()
        web.start(ui, config.WEB_PORT, sim, config.DB_PATH, inbox)
        print(f"로비폰 화면: http://localhost:{config.WEB_PORT}  (다른 기기: http://<Pi 주소>:{config.WEB_PORT})")

    store, client = Store(config.DB_PATH), make_client()
    if client.health():
        print(f"단지 서버 연결됨: {config.APT_SERVER_URL}")
        client.log("system", True, "로비폰 시작")
    else:
        print("단지 서버에 연결할 수 없어요 → 오프라인 모드 (택배 QR만 허용)")

    stop, wake = threading.Event(), threading.Event()
    hardware = Hardware(config)
    if hardware.door_servo is not None or hardware.mock:
        from lobby import web as lobby_web
        lobby_web.door_opener = hardware.open_door  # 방향 B: 세대 도어락도 이 문을 연다
    from common.demo_stop import stop_demo
    hardware.on_stop_hold(stop_demo)
    lobby = Lobby(store, client, trusted_keys, hardware, wake, ui)
    if ui and hardware.pir is not None:
        threading.Thread(target=presence_loop, args=(ui, hardware), daemon=True).start()
    threading.Thread(target=sync_loop, args=(stop, wake), daemon=True).start()

    if args.input == "stdin":
        codes = stdin_codes()
    else:
        pi_camera = False
        if args.input == "camera":
            kind = args.camera or config.CAMERA
            if kind == "picamera2" and not pi_camera_found():
                print("[카메라] Pi 카메라를 찾지 못했어요 → 발표자 iPad 카메라를 써요 (발표 화면에서 '카메라' 켜기)")
            else:
                from lobby.scanner import iter_qr_codes
                pi_camera = True
                # iPad 카메라 영상이 들어오는 동안에는 미리보기를 iPad 쪽으로
                preview = (lambda f: None if inbox.live() else ui.set_frame(f)) if ui else None
                camera = iter_qr_codes(kind, config.USB_CAMERA_INDEX, on_frame=preview)
                threading.Thread(target=camera_to_queue, args=(camera, scan_queue), daemon=True).start()
                print(f"{config.LOBBY_ID} 시작. QR을 카메라에 보여 주세요. (종료: Ctrl+C)")
        if not pi_camera:
            print(f"{config.LOBBY_ID} 시작. 발표자 iPad 카메라나 테스트 패널로 QR을 보내 주세요. (종료: Ctrl+C)")
        if inbox is not None:
            from common.remote_camera import iter_remote_codes
            remote = iter_remote_codes(inbox, on_frame=ui.set_frame if ui else None)
            threading.Thread(target=camera_to_queue, args=(remote, scan_queue), daemon=True).start()
            if ui:
                threading.Thread(target=camera_status_loop, args=(ui, inbox, pi_camera), daemon=True).start()
        codes = queue_codes(scan_queue)

    try:
        for text, decode_seconds in codes:
            lobby.handle(text, decode_seconds)
    except KeyboardInterrupt:
        print("\n종료합니다.")
    finally:
        stop.set()
        wake.set()


if __name__ == "__main__":
    main()
