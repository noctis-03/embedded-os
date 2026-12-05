"""실내 택배 배달 서비스(현관 한정 실내 배송): 판정기 · 도어락 QR 확인 · 단지 서버 연동 테스트."""
import datetime as dt
import tempfile
import unittest
import threading
import time
from unittest import mock
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apt_server.app import app
from common import clock
from common.tokens import make_parcel_token
from home import config
from home.judge import Delivery, Judge, Snapshot
from home.main import Home, create_app
from home.sensors import LD2410C, RemoteDevices, VirtualDevices


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.j = Judge()
        self.j.unlock(Delivery("CJ", "1111111111"), Snapshot(), 0.0)

    def kinds(self):
        return [e["kind"] for e in self.j.events]

    def test_normal_delivery_completes(self):
        j = self.j
        j.update(Snapshot(door_open=True), 1)
        j.update(Snapshot(zone="entry", count=1, door_open=True), 2)
        j.update(Snapshot(zone="entry", count=1, door_open=True, weight_g=2400), 3)
        j.update(Snapshot(zone="none", door_open=True, weight_g=2400), 4)
        j.update(Snapshot(zone="none", door_open=False, weight_g=2400), 5)
        self.assertEqual(j.state, "done")
        self.assertEqual(self.kinds(), ["unlock", "placed", "done"])
        self.assertFalse(j.alarm)

    def test_living_room_is_a_violation_with_alarm(self):
        j = self.j
        j.update(Snapshot(zone="entry", count=1, door_open=True), 1)
        j.update(Snapshot(zone="living", count=1, door_open=True), 2)
        self.assertEqual(j.state, "violation")
        self.assertTrue(j.alarm)
        self.assertIn("거실", j.events[-1]["text"])
        self.assertEqual(j.events[-1]["invoice"], "1111111111")          # 토큰 기록과 묶임
        j.update(Snapshot(zone="none", door_open=False), 3)              # 나가도 위반 기록은 남는다
        self.assertEqual(j.state, "violation")
        self.assertIn("left", self.kinds())
        j.alarm_off(4)
        self.assertFalse(j.alarm)

    def test_inner_door_and_two_people_are_violations(self):
        self.j.update(Snapshot(zone="entry", count=2, door_open=True), 1)
        self.assertIn("2명", self.j.delivery.violation)
        j = Judge(); j.unlock(Delivery("CJ", "2"), Snapshot(), 0)
        j.update(Snapshot(zone="entry", count=1, door_open=True, inner_open=True), 1)
        self.assertEqual(j.delivery.violation, "중문이 열렸어요")

    def test_dwell_warning_and_door_left_open(self):
        j = self.j
        j.update(Snapshot(zone="entry", count=1, door_open=True), 1)
        j.update(Snapshot(zone="entry", count=1, door_open=True), 1 + config.DWELL_WARN_SECONDS + 1)
        self.assertIn("dwell", self.kinds())
        t = 100
        j.update(Snapshot(zone="none", door_open=True), t)
        j.update(Snapshot(zone="none", door_open=True), t + config.DOOR_LEFT_OPEN_SECONDS + 1)
        self.assertIn("door_left_open", self.kinds())
        self.assertEqual(j.state, "delivering")                           # 문을 닫아야 완료
        j.update(Snapshot(zone="none", door_open=False), t + 20)
        self.assertEqual(j.state, "done")

    def test_relocks_when_nobody_opens_the_door(self):
        self.j.update(Snapshot(), config.UNLOCK_TIMEOUT_SECONDS + 1)
        self.assertEqual(self.j.state, "away")

    def test_radar_frame_parsing(self):
        frame = bytes.fromhex("f4f3f2f1 0d00 02aa 01 c800 3c 0000 00 c800 55 00 f8f7f6f5".replace(" ", ""))
        self.assertEqual(LD2410C.parse(frame), {"present": True, "state": 1, "distance_cm": 200})
        empty = bytes.fromhex("f4f3f2f1 0d00 02aa 00 0000 00 0000 00 0000 55 00 f8f7f6f5".replace(" ", ""))
        self.assertFalse(LD2410C.parse(empty)["present"])


class HomeScanTest(unittest.TestCase):
    def setUp(self):
        self.courier = Ed25519PrivateKey.generate()
        self.devices = VirtualDevices()
        self.home = Home(self.devices, {"CJ": self.courier.public_key()}, db_path=":memory:", apt_url="http://127.0.0.1:9")
        self.web = create_app(self.home).test_client()

    def token(self, ho=config.HO, expired=False, invoice="5368025335"):
        start = clock.now() - dt.timedelta(minutes=20) if expired else None
        return make_parcel_token(self.courier, "CJ", config.DONG, ho, invoice, not_before=start)

    def test_doorlock_accepts_this_unit_once(self):
        t = self.token()
        ok = self.web.post("/api/scan", json={"text": t}).get_json()
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(self.home.judge.state, "delivering")
        self.assertFalse(self.devices.locked)
        again = self.web.post("/api/scan", json={"text": t}).get_json()
        self.assertFalse(again["ok"])

    def test_doorlock_takes_the_qr_unit_rejects_visitor_and_open_inner_door(self):
        self.assertIn("공동현관", self.home.scan("V1.abc.1.sig")["reason"])
        self.assertIn("유효시간", self.home.scan(self.token(expired=True, invoice="1"))["reason"])
        self.devices.set(inner_open=True)
        self.assertIn("중문", self.home.scan(self.token(invoice="2"))["reason"])
        self.devices.set(inner_open=False)
        self.assertTrue(self.home.scan(self.token(invoice="2"))["ok"])     # 중문 때문에 거부된 QR은 소진되지 않음

    def test_model_door_becomes_the_unit_of_the_scanned_qr(self):
        # 시연: 호수를 정해 두지 않고, 찍은 택배 QR의 세대 현관이라고 본다
        res = self.home.scan(self.token(ho="503", invoice="9"))
        self.assertTrue(res["ok"], res["reason"])
        self.assertIn("503호", res["reason"])
        self.assertEqual(self.web.get("/api/state").get_json()["unit"]["ho"], "503")
        self.home.reset()
        self.assertEqual(self.web.get("/api/state").get_json()["unit"]["ho"], "1203")

    def test_sensor_override_drives_the_judge(self):
        self.home.scan(self.token())
        for values in ({"door_open": True}, {"zone": "entry"}, {"zone": "living"}):
            self.web.post("/api/sensors", json=values)
        state = self.web.get("/api/state").get_json()
        self.assertEqual(state["state"], "violation")
        self.assertTrue(state["buzzer"])
        self.assertTrue(self.devices.buzzer)
        self.web.post("/api/alarm/off")
        self.assertFalse(self.web.get("/api/state").get_json()["buzzer"])

    def test_next_delivery_after_violation_once_courier_left(self):
        self.home.scan(self.token())
        for values in ({"door_open": True, "zone": "entry", "count": 1}, {"zone": "living"}):
            self.web.post("/api/sensors", json=values)
        nxt = self.token(ho="1205", invoice="77")
        self.assertIn("배송 중", self.home.scan(nxt)["reason"])            # 아직 안에 있음
        for values in ({"zone": "entry"}, {"zone": "none", "count": 0}, {"door_open": False}):
            self.web.post("/api/sensors", json=values)
        res = self.home.scan(nxt)                                           # 나가고 문 닫힘 → 다음 배송
        self.assertTrue(res["ok"], res["reason"])
        self.assertEqual(self.home.judge.state, "delivering")


class AptHomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.config["DB_PATH"] = Path(self.tmp.name) / "apt.db"
        self.web = app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_events_consent_and_pages(self):
        ev = {"dong": "101", "ho": "1203", "kind": "violation", "level": "no", "text": "위반 · 거실 쪽으로 들어왔어요",
              "company": "CJ", "invoice": "5368025335"}
        self.assertTrue(self.web.post("/api/home/event", json=ev).get_json()["ok"])
        self.assertEqual(self.web.post("/api/home/event", json=ev, environ_base={"REMOTE_ADDR": "10.42.0.9"}).status_code, 403)
        # 도어락 열림은 출입 기록에도 남지만, 공동현관 사건이 아니라 세대 도어락 사건(door)으로 구분된다
        self.web.post("/api/home/event", json={**ev, "dong": "102", "ho": "503", "kind": "unlock", "level": "ok", "text": "도어락 QR 통과"})
        door = [e for e in self.web.get("/api/live").get_json()["events"] if e["door"]]
        self.assertEqual(len(door), 1)
        self.assertEqual((door[0]["dong"], door[0]["unit"]), ("102", {"dong": "102", "ho": "503"}))
        inner = self.web.get("/home/101/1203/inner.json").get_json()
        self.assertTrue(inner["consent"])
        self.assertEqual(inner["events"][0]["invoice"], "5368025335")
        self.web.post("/home/101/1203/consent", json={"on": False})
        self.assertFalse(self.web.post("/api/home/verify", json={"dong": "101", "ho": "1203", "key": "CJ:1"}).get_json()["consent"])
        page = self.web.get("/present/inner").get_data(as_text=True)
        for text in ("실내 택배 배달 서비스 시연", "시나리오 보기", "정상 배송", "거실 진입 경보", "/present/api/home/state"):
            self.assertIn(text, page)
        state = self.web.get("/present/api/home/state").get_json()          # 세대 모듈이 꺼져 있어도 응답
        self.assertFalse(state["home"]["ok"])
        self.assertEqual(state["events"][0]["kind"], "violation")
        self.assertIn("현관 안으로 받기", self.web.get("/home/101/1203/parcels").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()


class Esp32IoTest(unittest.TestCase):
    """세대 도어락 ESP32: /api/io 로 리드 스위치 값을 보내고 도어락·부저 상태를 받는다."""

    def setUp(self):
        self.courier = Ed25519PrivateKey.generate()
        self.devices = RemoteDevices()
        self.home = Home(self.devices, {"CJ": self.courier.public_key()}, db_path=":memory:", apt_url="http://127.0.0.1:9")
        self.web = create_app(self.home).test_client()

    def test_waits_like_virtual_until_esp32_reports(self):
        self.assertFalse(self.devices.real)
        self.assertEqual(self.home.state()["devices"], "virtual")
        res = self.web.post("/api/io", json={"door_open": True, "inner_open": False}).get_json()
        self.assertEqual(res, {"ok": True, "locked": True, "buzzer": False})
        state = self.home.state()
        self.assertEqual(state["devices"], "hardware")
        self.assertTrue(state["sensors"]["door_open"] and state["parts"]["relay"])

    def test_unlock_and_open_inner_door_reach_esp32(self):
        self.web.post("/api/io", json={"door_open": False, "inner_open": True})
        token = make_parcel_token(self.courier, "CJ", config.DONG, config.HO, "77")
        self.assertIn("중문", self.home.scan(token)["reason"])               # ESP32가 보낸 중문 열림으로 거부
        self.web.post("/api/io", json={"door_open": False, "inner_open": False})
        self.assertTrue(self.home.scan(token)["ok"])
        self.assertFalse(self.web.post("/api/io", json={}).get_json()["locked"])   # ESP32는 서보를 연다

    def test_marks_esp32_gone_after_timeout(self):
        self.web.post("/api/io", json={})
        self.devices.last_seen -= config.ESP32_TIMEOUT_SECONDS + 1
        self.assertEqual(self.home.state()["devices"], "virtual")
        self.assertEqual(self.home.state()["parts"], {})

    def test_ultrasonic_distance_becomes_zone(self):
        line, empty = config.ULTRASONIC_LINE_CM, config.ULTRASONIC_EMPTY_CM
        mid = (line + empty) / 2

        def send(cm, times=1):
            for _ in range(times):
                self.web.post("/api/io", json={"door_open": True, "inner_open": False, "distance_cm": cm})
            return self.home.state()["sensors"]

        self.assertEqual(send(mid, 2)["zone"], "entry")                  # 현관
        self.assertTrue(self.home.state()["parts"]["radar"])
        self.assertEqual(send(line - 1)["zone"], "entry")                # 한 번 튄 값은 무시
        self.assertEqual(send(line - 1)["zone"], "living")               # 연달아 나오면 선 넘음
        self.assertLess(self.home.state()["sensors"]["y_cm"], config.RADAR_ENTRY_MIN_CM)
        self.assertEqual(send(-1, 2)["zone"], "none")                    # 반사 없음 = 비어 있음
        self.assertEqual(send(empty + 5, 2)["zone"], "none")

    def test_pressure_sensor_becomes_weight(self):
        self.enterContext(mock.patch.object(config, "PRESSURE_INVERT", False))
        self.web.post("/api/io", json={"pressure_raw": config.PRESSURE_ZERO_RAW - 20})
        state = self.home.state()
        self.assertEqual(state["sensors"]["weight_g"], 0)
        self.assertTrue(state["parts"]["weight"])
        raw = config.PRESSURE_ZERO_RAW * 2 + (config.PLACED_MIN_GRAMS + 50) / config.PRESSURE_G_PER_RAW
        self.web.post("/api/io", json={"pressure_raw": raw})
        self.assertGreaterEqual(self.home.state()["sensors"]["weight_g"], config.PLACED_MIN_GRAMS)

    def test_pressure_auto_zero_with_pulldown(self):
        """S-GND 저항을 달아 빈 매트가 3800이 되어도 0g, 상자로 조금만 내려가도 무게가 된다."""
        self.enterContext(mock.patch.object(config, "PRESSURE_INVERT", True))
        for raw in (3800, 3790, 3805):                                           # 빈 매트 (흔들림)
            self.web.post("/api/io", json={"pressure_raw": raw})
            self.assertEqual(self.home.state()["sensors"]["weight_g"], 0)
        self.web.post("/api/io", json={"pressure_raw": 3805 - config.PRESSURE_ZERO_RAW
                                       - config.PLACED_MIN_GRAMS / config.PRESSURE_G_PER_RAW - 5})  # 상자
        self.assertGreaterEqual(self.home.state()["sensors"]["weight_g"], config.PLACED_MIN_GRAMS)
        self.web.post("/api/io", json={"pressure_raw": 3800})                  # 치움
        self.assertEqual(self.home.state()["sensors"]["weight_g"], 0)

    def test_inverted_pressure_module(self):
        with mock.patch.object(config, "PRESSURE_INVERT", True):
            self.web.post("/api/io", json={"pressure_raw": 4095})                  # 빈 매트
            self.assertEqual(self.home.state()["sensors"]["weight_g"], 0)
            self.web.post("/api/io", json={"pressure_raw": 1500})                  # 눌림
            self.assertGreaterEqual(self.home.state()["sensors"]["weight_g"], config.PLACED_MIN_GRAMS)

    def test_io_refused_when_not_esp32_mode(self):
        web = create_app(Home(VirtualDevices(), {}, db_path=":memory:", apt_url="http://127.0.0.1:9")).test_client()
        self.assertEqual(web.post("/api/io", json={}).status_code, 409)


class SharedLobbyDoorTest(unittest.TestCase):
    """방향 B: 도어락 택배 QR이 통과하면 공동현관 모터 문(로비폰)에 열어 달라고 한다."""

    def test_unlock_asks_lobby_to_open_door(self):
        courier = Ed25519PrivateKey.generate()
        home = Home(RemoteDevices(), {"CJ": courier.public_key()}, db_path=":memory:", apt_url="http://127.0.0.1:9")
        token = make_parcel_token(courier, "CJ", config.DONG, config.HO, "991")
        with mock.patch("home.main.requests.post") as post, mock.patch.object(config, "SHARED_LOBBY_DOOR", True):
            self.assertTrue(home.scan(token)["ok"])
            for _ in range(50):
                if post.called:
                    break
                time.sleep(0.02)
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], config.LOBBY_DOOR_URL)

    def test_lobby_door_api_only_local_and_calls_opener(self):
        from lobby import web as lobby_web
        from lobby.ui_state import UIState
        opened = threading.Event()
        client = lobby_web.create_app(UIState("101동")).test_client()
        with mock.patch.object(lobby_web, "door_opener", lambda s: opened.set()):
            self.assertEqual(client.post("/api/door/open", environ_base={"REMOTE_ADDR": "10.42.0.5"}).status_code, 403)
            self.assertEqual(client.post("/api/door/open", json={"seconds": 1},
                                         environ_base={"REMOTE_ADDR": "127.0.0.1"}).status_code, 200)
            self.assertTrue(opened.wait(1))
