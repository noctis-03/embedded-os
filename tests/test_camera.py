"""발표자 iPad 카메라 (Pi 카메라 대신): 프레임 받기, 넘겨주기, QR 읽기."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from apt_server.app import app as apt_app
from common.remote_camera import FrameInbox, dedupe
from lobby.ui_state import UIState
from lobby.web import create_app

try:
    import cv2
    import numpy as np
    import qrcode
except ImportError:                      # OpenCV가 없는 개발 컴퓨터
    cv2 = None


def qr_jpeg(text: str) -> bytes:
    """카메라가 찍은 것처럼: 회색 바탕 640×480 가운데에 QR."""
    img = np.array(qrcode.make(text).convert("L"))
    q = cv2.resize(img, (340, 340), interpolation=cv2.INTER_NEAREST)
    frame = np.full((480, 640, 3), 200, np.uint8)
    frame[70:410, 150:490] = cv2.cvtColor(q, cv2.COLOR_GRAY2BGR)
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        apt_app.config["DB_PATH"] = Path(self.tmp.name) / "apt.db"
        apt_app.config["TESTING"] = True
        self.web = apt_app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_presenter_sends_and_frames_go_to_lobby_or_door(self):
        outsider = {"REMOTE_ADDR": "10.42.0.9"}
        res = self.web.post("/api/cam/frame?target=lobby&device=x", data=b"jpg", environ_base=outsider)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(self.web.post("/api/cam/frame?target=kitchen", data=b"jpg").status_code, 400)
        self.assertEqual(self.web.post("/api/cam/frame?target=lobby", data=b"").status_code, 400)
        calls = []

        class Res:
            ok = True

        class Session:
            def post(self, url, data=None, **kw):
                calls.append((url, data))
                return Res()

        with mock.patch("apt_server.app._cam_session", Session()):
            self.assertTrue(self.web.post("/api/cam/frame?target=lobby", data=b"jpg1").get_json()["ok"])
            self.assertTrue(self.web.post("/api/cam/frame?target=door", data=b"jpg2").get_json()["ok"])
        self.assertEqual(calls, [("http://127.0.0.1:8000/api/frame", b"jpg1"),
                                 ("http://127.0.0.1:8200/api/frame", b"jpg2")])

    def test_lobby_accepts_frames_only_from_this_pi(self):
        inbox = FrameInbox()
        web = create_app(UIState("101동"), None, None, inbox).test_client()
        self.assertEqual(web.post("/api/frame", data=b"x", environ_base={"REMOTE_ADDR": "10.42.0.9"}).status_code, 403)
        self.assertFalse(inbox.live())
        self.assertTrue(web.post("/api/frame", data=b"x").get_json()["ok"])
        self.assertTrue(inbox.live())
        self.assertEqual(create_app(UIState("102동")).test_client().post("/api/frame", data=b"x").status_code, 404)


class DedupeTest(unittest.TestCase):
    def test_same_qr_once_while_held_in_front_of_camera(self):
        codes = [("A", 0.0), ("A", 0.0), ("B", 0.0), ("A", 0.0)]
        self.assertEqual([t for t, _ in dedupe(codes, ignore_seconds=5)], ["A", "B"])
        # 들고 있는 동안(계속 보임)은 시간이 지나도 다시 읽지 않고, 치웠다가 다시 보이면 읽는다
        times = iter([0, 3, 6, 9, 20])
        with mock.patch("common.remote_camera.time.monotonic", lambda: next(times)):
            self.assertEqual([t for t, _ in dedupe([("A", 0)] * 5, ignore_seconds=5)], ["A", "A"])


@unittest.skipIf(cv2 is None, "OpenCV 없음")
class DecodeTest(unittest.TestCase):
    def test_reads_qr_from_ipad_frame(self):
        from common.remote_camera import iter_remote_codes
        inbox, stop, got = FrameInbox(), threading.Event(), []

        def read():
            for text, _ in iter_remote_codes(inbox, stop=stop):
                got.append(text)
                stop.set()
        worker = threading.Thread(target=read, daemon=True)
        worker.start()
        inbox.put(qr_jpeg("P1.test-token"))
        worker.join(5)
        self.assertEqual(got, ["P1.test-token"])


class PiScreenTest(unittest.TestCase):
    """Pi 모니터: 로비폰 화면 오른쪽 3D, 발표자가 실내 배송 시연을 열면 도어락 화면."""

    def test_presenter_stage_follows_open_demo_screen(self):
        from apt_server import app as app_module
        import time as _t
        tmp = tempfile.TemporaryDirectory()
        apt_app.config["DB_PATH"] = Path(tmp.name) / "apt.db"
        web = apt_app.test_client()
        saved = dict(app_module._presenter)
        try:
            app_module._presenter["device"] = "ipadX"
            for detail, stage in (("실내 택배 배달 서비스 시연", "inner"), ("관리사무소 시연", "office"),
                                  ("택배사 서버 시연", "courier"), ("발표자 홈", "home")):
                app_module._presence["ipadX"] = {"role": "presenter", "seen": _t.monotonic(), "kind": "iPad", "detail": detail}
                self.assertEqual(web.get("/api/presenter").get_json()["stage"], stage, detail)
        finally:
            app_module._presenter.update(saved)
            app_module._presence.pop("ipadX", None)
            tmp.cleanup()

    def test_lobby_serves_3d_files_and_door_screen(self):
        web = create_app(UIState("101동 공동현관")).test_client()
        self.assertEqual(web.get("/static/scene3d.js").status_code, 200)
        self.assertEqual(web.get("/static/home3d.js").status_code, 200)
        self.assertEqual(web.get("/static/vendor/three-bundle.js").status_code, 200)
        self.assertEqual(web.get("/static/ipadcam.js").status_code, 404)        # 3D에 필요한 것만
        page = web.get("/").get_data(as_text=True)
        self.assertIn('id="near"', page)
        self.assertIn("세대 도어락", web.get("/door").get_data(as_text=True))
        quad = web.get("/pi").get_data(as_text=True)                      # Pi 모니터 4분할
        for src in ('src="/"', 'src="/?panel=3d"', 'src="/door?panel=ui"', 'src="/door?panel=3d"'):
            self.assertIn(src, quad)
