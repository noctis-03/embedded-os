"""로비폰 화면 테스트: 사유 문구, 화면 상태 변화, 웹 경로, 네트워크 차단 스위치."""
import datetime as dt
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apt_server.app import app as apt_app
from common.tokens import make_parcel_token
from lobby import config
from lobby.main import Lobby
from lobby.messages import friendly
from lobby.server_client import AptClient, ServerDown
from lobby.store import Store
from lobby.ui_state import UIState
from lobby.web import create_app
from tests.test_system import TestClient


class MessagesTest(unittest.TestCase):
    def test_known_reasons(self):
        self.assertEqual(friendly("만료된 QR (캡처 의심)", False)[0], "이 QR은 만료됐어요")
        self.assertEqual(friendly("이미 사용된 QR (102동 로비)", False)[0], "이미 사용된 택배 QR이에요")
        self.assertIn("새 링크", friendly("이미 사용된 초대", False)[1])        # 방문자는 그대로
        self.assertEqual(friendly("서명 불일치 (위조 의심)", False)[0], "확인할 수 없는 QR이에요")
        self.assertIn("102동", friendly("다른 동(101동) 택배", False, "102")[1])
        self.assertEqual(friendly("택배 QR 확인 (온라인)", True), ("문이 열렸어요", ""))

    def test_unknown_reason_falls_back(self):
        self.assertEqual(friendly("처음 보는 사유", False), ("들어갈 수 없어요", "처음 보는 사유"))


class UIStateTest(unittest.TestCase):
    def test_wait_change_wakes_on_update(self):
        state = UIState("101동 로비")
        version, _ = state.snapshot()
        threading.Timer(0.05, lambda: state.update(status="checking")).start()
        new_version, data = state.wait_change(version, timeout=2)
        self.assertGreater(new_version, version)
        self.assertEqual(data["status"], "checking")

    def test_same_value_does_not_bump_version(self):
        state = UIState("x")
        state.update(online=True)
        version, _ = state.snapshot()
        state.update(online=True)
        self.assertEqual(state.snapshot()[0], version)


class KioskFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        apt_app.config["DB_PATH"] = Path(self.tmp.name) / "apt.db"
        self.client = TestClient(apt_app.test_client())
        self.store = Store(Path(self.tmp.name) / "lobby.db")
        self.courier = Ed25519PrivateKey.generate()
        self.ui = UIState(config.LOBBY_ID)
        self.lobby = Lobby(self.store, self.client, {"CJ": self.courier.public_key()}, ui=self.ui)
        self.updates = []           # 화면 상태 변경 기록
        original = self.ui.update

        def record(**changes):
            self.updates.append(changes)
            original(**changes)
        self.ui.update = record
        patcher = mock.patch.multiple(config, CHECKING_MIN_SECONDS=0, STEP_SECONDS=0, DOOR_OPEN_SECONDS=0,
                                      DENIED_SHOW_SECONDS=0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def parcel(self, invoice):
        return make_parcel_token(self.courier, "CJ", "101", "1203", invoice)

    def statuses(self):
        return [u["status"] for u in self.updates if "status" in u]

    def test_allowed_screen_sequence(self):
        self.lobby.handle(self.parcel("1"))
        self.assertEqual(self.statuses(), ["checking", "allowed", "idle"])
        allowed = next(u for u in self.updates if u.get("status") == "allowed")
        self.assertEqual(allowed["label"], "101동 1203호 택배")

    def test_denied_screen_shows_friendly_text(self):
        self.lobby.handle("hello")
        self.assertEqual(self.statuses(), ["checking", "denied", "idle"])
        denied = next(u for u in self.updates if u.get("status") == "denied")
        self.assertEqual(denied["title"], "출입용 QR이 아니에요")
        self.assertEqual(denied["reason"], "알 수 없는 QR")


class KioskWebTest(unittest.TestCase):
    def setUp(self):
        self.state = UIState("101동 로비")
        self.web = create_app(self.state).test_client()
        self.addCleanup(setattr, AptClient, "blocked", False)

    def test_page_and_state(self):
        page = self.web.get("/").get_data(as_text=True)
        self.assertIn("101동 로비", page)
        self.assertIn("EventSource", page)
        self.assertEqual(self.web.get("/api/state").get_json()["status"], "idle")

    def test_network_toggle_blocks_client(self):
        res = self.web.post("/api/network", json={"blocked": True}).get_json()
        self.assertTrue(res["blocked"])
        self.assertTrue(self.state.data["blocked"])
        client = AptClient("https://127.0.0.1:1", "x", "101")
        with self.assertRaises(ServerDown):
            client.verify_visitor("V1.a.1.b")
        self.web.post("/api/network", json={"blocked": False})
        self.assertFalse(AptClient.blocked)

    def test_scan_endpoint_feeds_queue_only_when_enabled(self):
        self.assertEqual(self.web.post("/api/scan", json={"text": "P1.x"}).status_code, 404)
        import queue
        q = queue.Queue()
        web = create_app(self.state, q).test_client()
        self.assertTrue(web.post("/api/scan", json={"text": "P1.abc"}).get_json()["ok"])
        self.assertEqual(q.get_nowait(), ("P1.abc", 0.0))
        self.assertEqual(web.post("/api/scan", json={"text": ""}).status_code, 400)

    def test_state_has_version(self):
        self.assertIn("version", self.web.get("/api/state").get_json())

    def test_events_stream_sends_state(self):
        response = self.web.get("/events", buffered=False)
        first = next(response.response).decode()
        response.close()
        self.assertTrue(first.startswith("data: "))
        self.assertEqual(json.loads(first[6:])["lobby"], "101동 로비")


    def test_pi_kiosk_goes_back_to_setup_when_presenter_released(self):
        from unittest import mock
        page = self.web.get("/").get_data(as_text=True)
        self.assertIn("https://localhost:5000/setup", page)
        self.assertIn("window.top === window", page)            # 테스트 패널 안에서는 안 바뀜

        class Res:
            def __init__(self, claimed): self.claimed = claimed
            def json(self): return {"claimed": self.claimed}

        with mock.patch("requests.get", return_value=Res(False)):
            self.assertFalse(self.web.get("/api/presenter").get_json()["claimed"])
        with mock.patch("requests.get", side_effect=__import__("requests").RequestException):
            self.assertTrue(self.web.get("/api/presenter").get_json()["claimed"])   # 서버 꺼짐 → 그대로
        from lobby.server_client import AptClient
        AptClient.blocked = True
        self.addCleanup(setattr, AptClient, "blocked", False)
        with mock.patch("requests.get", return_value=Res(False)):
            self.assertTrue(self.web.get("/api/presenter").get_json()["claimed"])   # 차단 시연 중 → 그대로

if __name__ == "__main__":
    unittest.main()


class PresenceTest(unittest.TestCase):
    """접근 감지 PIR: 사람이 다가오면 화면을 켜고, 마지막 감지 뒤 일정 시간 지나면 어둡게."""

    def test_hold_keeps_screen_on_after_motion_stops(self):
        from lobby.hardware import PresenceHold
        hold = PresenceHold(10)
        self.assertFalse(hold.update(False, 0))        # 아직 아무도 안 옴
        self.assertTrue(hold.update(True, 1))          # 감지
        self.assertTrue(hold.update(False, 10.5))      # PIR은 꺼졌지만 10초 안
        self.assertFalse(hold.update(False, 11.5))     # 10초 지남 → 어둡게

    def test_no_pir_leaves_presence_unknown(self):
        self.assertIsNone(UIState("101동 로비").snapshot()[1]["presence"])   # None이면 화면은 늘 켜짐

    def test_kiosk_dims_only_when_idle_and_nobody(self):
        page = (Path(__file__).resolve().parent.parent / "lobby" / "templates" / "kiosk.html").read_text()
        self.assertIn('st.status === "idle" && st.presence === false', page)
        self.assertIn('id="sleep"', page)


class PresencePauseTest(unittest.TestCase):
    """로비폰 화면의 '자동 꺼짐 멈춤' 버튼."""

    def test_pause_toggles_state(self):
        state = UIState("101동 로비")
        web = create_app(state).test_client()
        self.assertFalse(state.data["presence_paused"])
        self.assertTrue(web.post("/api/presence/pause", json={"paused": True}).get_json()["paused"])
        self.assertTrue(state.data["presence_paused"])
        self.assertFalse(web.post("/api/presence/pause", json={}).get_json()["paused"])   # 값 없으면 반대로

    def test_kiosk_never_dims_while_paused(self):
        page = (Path(__file__).resolve().parent.parent / "lobby" / "templates" / "kiosk.html").read_text()
        self.assertIn("st.presence === false && !st.presence_paused", page)


class MotorDoorTest(unittest.TestCase):
    """공동현관 문 모터 (130 모터 + 드라이버): 열기 = IN+ 쪽, 닫기 = IN- 쪽, 정해진 시간 뒤 멈춤."""

    def setUp(self):
        try:
            from gpiozero import Device
            from gpiozero.pins.mock import MockFactory, MockPWMPin
        except ImportError:
            self.skipTest("gpiozero 없음")
        Device.pin_factory = MockFactory(pin_class=MockPWMPin)
        self.factory = Device.pin_factory

    def tearDown(self):
        self.factory.reset()

    def test_open_close_and_stop(self):
        import time as _t
        from common.motor_door import MotorDoor
        door = MotorDoor(12, 13, speed=0.4, open_seconds=0.15, close_seconds=0.15, kick_seconds=0.03,
                         close_at_start=False)
        a, b = self.factory.pin(12), self.factory.pin(13)
        door.on()
        _t.sleep(0.01)
        self.assertEqual((a.state, b.state), (1.0, 0))             # 출발: 세게
        _t.sleep(0.06)
        self.assertAlmostEqual(a.state, 0.4)                        # 이어서 약하게
        _t.sleep(0.2)
        self.assertEqual((a.state, b.state), (0, 0))               # 멈춤
        door.off()
        _t.sleep(0.08)
        self.assertEqual(a.state, 0)
        self.assertAlmostEqual(b.state, 0.4)                        # 닫기는 반대쪽
        door.on()                                                   # 닫는 중에 열기 → 닫기를 끊고 열기
        _t.sleep(0.01)
        self.assertEqual((a.state, b.state), (1.0, 0))
        _t.sleep(0.25)
        door.close()

    def test_reverse_swaps_direction(self):
        import time as _t
        from common.motor_door import MotorDoor
        door = MotorDoor(12, 13, open_seconds=0.1, reverse=True, close_at_start=False)
        door.on()
        _t.sleep(0.01)
        self.assertEqual(self.factory.pin(13).state, 1.0)
        _t.sleep(0.2)
        door.close()

    def test_door_kind_from_config(self):
        from types import SimpleNamespace
        from lobby.hardware import door_kind
        self.assertEqual(door_kind(SimpleNamespace(DOOR_KIND="motor")), "motor")
        self.assertEqual(door_kind(SimpleNamespace(USE_DOOR_SERVO=True)), "servo")     # 예전 설정
        self.assertEqual(door_kind(SimpleNamespace()), "none")


class MotorPwmTest(MotorDoorTest):
    def test_pwm_frequency_can_change(self):
        from common.motor_door import MotorDoor
        door = MotorDoor(12, 13, close_at_start=False, pwm_hz=1000)
        self.assertEqual(self.factory.pin(12).frequency, 1000)
        door.set_pwm_hz(500)
        self.assertEqual(self.factory.pin(13).frequency, 500)
        door.close()


class OledRenderTest(unittest.TestCase):
    def test_pages_layout_and_wrap(self):
        from PIL import Image
        from common import oled
        image = Image.new("1", (128, 64), 0)
        image.putpixel((0, 0), 1)
        image.putpixel((5, 9), 1)              # 페이지 1, 1번 비트
        data = oled.to_pages(image)
        self.assertEqual(len(data), 1024)
        self.assertEqual(data[0], 0b1)
        self.assertEqual(data[128 + 5], 0b10)
        font = oled.load_font(12)
        lines = oled.wrap("가나다라마바사아자차카타파하" * 2, font)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(font.getlength(line) <= 128 for line in lines))
        self.assertEqual(oled.render("출입 허용", "긴 글 " * 30).size, (128, 64))

    def test_hardware_survives_without_oled(self):
        from lobby.hardware import Hardware

        class Cfg:
            USE_GPIO = False
            USE_OLED = True
            LOBBY_DONG = "101"
        hw = Hardware(Cfg)
        self.assertIsNone(hw.oled)
        hw.show("출입 허용")


class DemoStopTest(unittest.TestCase):
    """시연 끄기: 로비폰 화면 구석(A)은 Pi 자신만, 실물 버튼(D)은 길게 눌러야."""

    def test_stop_api_only_from_pi_itself(self):
        from lobby.ui_state import UIState
        from lobby.web import create_app
        web = create_app(UIState("101동")).test_client()
        with mock.patch("common.demo_stop.stop_demo") as stop, mock.patch("threading.Timer") as timer:
            res = web.post("/api/stop", environ_base={"REMOTE_ADDR": "10.42.0.23"})
            self.assertEqual(res.status_code, 403)
            timer.assert_not_called()
            res = web.post("/api/stop", environ_base={"REMOTE_ADDR": "127.0.0.1"})
            self.assertEqual(res.status_code, 200)
            timer.assert_called_once()
            stop.assert_not_called()                  # 응답을 먼저 보내고 Timer가 끈다

    def test_parent_detection(self):
        import os
        from common.demo_stop import parent_is_run_py
        self.assertFalse(parent_is_run_py(os.getpid()))
        self.assertFalse(parent_is_run_py(999999999))

    def test_button_hold_calls_stop(self):
        try:
            from gpiozero import Device
            from gpiozero.pins.mock import MockFactory
        except ImportError:
            self.skipTest("gpiozero 없음")
        Device.pin_factory = MockFactory()
        try:
            from lobby.hardware import Hardware

            class Cfg:
                USE_GPIO = True
                USE_RELAY = False
                PIN_LED_GREEN, PIN_LED_YELLOW, PIN_LED_RED, PIN_BUZZER = 22, 23, 24, 5
                DOOR_KIND = "none"
                USE_STOP_BUTTON = True
                STOP_BUTTON_MODULE = False
                PIN_STOP_BUTTON = 16
                STOP_HOLD_SECONDS = 0.2
                LOBBY_DONG = "101"
            hw = Hardware(Cfg)
            called = threading.Event()
            hw.on_stop_hold(called.set)
            pin = Device.pin_factory.pin(16)
            pin.drive_low()                            # 누름 (풀업 → GND)
            pin.drive_high()                           # 짧게 떼면 아무 일 없음
            self.assertFalse(called.wait(0.4))
            pin.drive_low()
            self.assertTrue(called.wait(1.0))          # 길게 누르면 끈다
            pin.drive_high()
        finally:
            Device.pin_factory.reset()
            Device.pin_factory = None

    def test_three_pin_module_polarity_detected(self):
        try:
            from gpiozero import Device
            from gpiozero.pins.mock import MockFactory
        except ImportError:
            self.skipTest("gpiozero 없음")
        Device.pin_factory = MockFactory()
        try:
            from lobby.hardware import make_stop_button

            class Cfg:
                PIN_STOP_BUTTON, STOP_BUTTON_MODULE, STOP_HOLD_SECONDS = 16, True, 3
            pin = Device.pin_factory.pin(16)
            pin.drive_high()                           # 평소 HIGH 모듈 → 누르면 LOW
            b, _ = make_stop_button(Cfg)
            self.assertFalse(b.is_pressed)
            pin.drive_low()
            self.assertTrue(b.is_pressed)
            b.close()
            pin.drive_low()                            # 평소 LOW 모듈 → 누르면 HIGH
            b, _ = make_stop_button(Cfg)
            self.assertFalse(b.is_pressed)
            pin.drive_high()
            self.assertTrue(b.is_pressed)
            b.close()
        finally:
            Device.pin_factory.reset()
            Device.pin_factory = None
