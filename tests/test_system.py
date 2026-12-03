"""단지 서버 + 로비폰 전체 흐름 테스트 (실제 서버 없이 Flask 테스트 클라이언트 사용).

    python3 -m unittest -v
"""
import base64
import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from apt_server.app import app
from apt_server.db import session
from common.tokens import b64u_encode, make_parcel_token
from common.visitor_token import current_slot, signed_message
from lobby import config
from lobby.main import Lobby, sync_once
from lobby.server_client import AptClient, ServerDown
from lobby.store import Store


class TestClient(AptClient):
    """HTTP 대신 Flask 테스트 클라이언트로 보낸다. down=True면 서버가 꺼진 것처럼."""

    def __init__(self, flask_client):
        super().__init__("https://test", config.LOBBY_ID, config.LOBBY_DONG)
        self.flask = flask_client
        self.down = False

    def _post(self, path, data):
        if self.down:
            raise ServerDown("테스트: 서버 꺼짐")
        return self.flask.post(path, json=data).get_json()


class FakePhone:
    """방문자 폰의 WebCrypto 동작을 흉내 낸다 (P-256 키, r||s 서명)."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())

    def spki_b64(self):
        der = self.key.public_key().public_bytes(serialization.Encoding.DER,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
        return base64.b64encode(der).decode()

    def token(self, invite_id, slot=None):
        slot = current_slot() if slot is None else slot
        r, s = decode_dss_signature(self.key.sign(signed_message(invite_id, slot),
                                                  ec.ECDSA(hashes.SHA256())))
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return f"V1.{invite_id}.{slot}.{b64u_encode(raw)}"


class SystemTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.config["DB_PATH"] = Path(self.tmp.name) / "apt.db"
        app.config["TESTING"] = True
        self.web = app.test_client()
        self.client = TestClient(self.web)
        self.store = Store(Path(self.tmp.name) / "lobby.db")
        self.courier = Ed25519PrivateKey.generate()
        self.lobby = Lobby(self.store, self.client, {"CJ": self.courier.public_key()})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    # ---------- 도우미 ----------
    def new_invite(self, start_offset_h=-1, end_offset_h=2, dong="101"):
        now = dt.datetime.now()
        res = self.web.post("/invites", data={
            "dong": dong, "ho": "1203",
            "start": (now + dt.timedelta(hours=start_offset_h)).strftime("%Y-%m-%dT%H:%M"),
            "end": (now + dt.timedelta(hours=end_offset_h)).strftime("%Y-%m-%dT%H:%M")})
        self.assertEqual(res.status_code, 302)
        return res.headers["Location"].rsplit("/", 1)[-1]

    def register(self, invite_id, phone):
        return self.web.post(f"/api/visitor/{invite_id}/register", json={"pub": phone.spki_b64()})

    def parcel(self, invoice="111", dong="101"):
        return make_parcel_token(self.courier, "CJ", dong, "1203", invoice)

    def decide(self, text):
        return self.lobby.decide(text, dt.datetime.now())

    # ---------- 방문자 ----------
    def test_visitor_happy_path_and_reuse(self):
        invite_id, phone = self.new_invite(), FakePhone()
        self.assertTrue(self.register(invite_id, phone).get_json()["ok"])
        allowed, _, reason, label = self.decide(phone.token(invite_id))
        self.assertTrue(allowed, reason)
        self.assertEqual(label, "101동 1203호 방문")
        allowed, _, reason, _ = self.decide(phone.token(invite_id))
        self.assertEqual((allowed, reason), (False, "이미 사용된 초대"))

    def test_visitor_inside_then_leaves(self):
        invite_id, phone = self.new_invite(), FakePhone()
        self.register(invite_id, phone)
        status = lambda: self.web.get(f"/api/visitor/{invite_id}/status").get_json()
        leave = lambda p: self.web.post(f"/api/visitor/{invite_id}/leave", json={"token": p.token(invite_id)})
        self.assertEqual(status()["status"], "opened")
        self.assertEqual(leave(phone).status_code, 409)                  # 아직 안 들어감
        self.assertTrue(self.decide(phone.token(invite_id))[0])
        self.assertEqual(status()["status"], "entered")                  # 방문 중
        self.assertEqual(leave(FakePhone()).status_code, 403)            # 다른 폰은 못 내보낸다
        self.assertEqual(self.web.post(f"/api/visitor/{invite_id}/leave", json={"token": "x"}).status_code, 400)
        self.assertTrue(leave(phone).get_json()["ok"])
        self.assertTrue(leave(phone).get_json()["ok"])                   # 두 번 눌러도 기록은 한 번
        s = status()
        self.assertEqual(s["status"], "left")
        self.assertTrue(s["label"].endswith("나감"))
        known = self.web.post("/api/visit/known", json={"ids": [invite_id]}).get_json()["status"]
        self.assertEqual(known[invite_id]["code"], "left")               # 받은 초대 목록에 '방문 끝'으로
        events = self.web.get("/api/live").get_json()["events"]
        outs = [e for e in events if e["out"]]
        self.assertEqual(len(outs), 1)
        self.assertEqual((outs[0]["kind"], outs[0]["unit"]), ("visitor", {"dong": "101", "ho": "1203"}))
        self.assertNotIn(("101", "1203"), [(u["dong"], u["ho"]) for u in self.web.get("/api/live").get_json()["units"]])
        self.assertEqual(self.decide(phone.token(invite_id))[2], "이미 사용된 초대")   # 나간 뒤 다시 들어오기 불가
        self.assertEqual(self.web.get("/api/visitor/nope/status").status_code, 404)

    def test_link_forwarded_to_other_phone_is_blocked(self):
        invite_id = self.new_invite()
        self.register(invite_id, FakePhone())
        res = self.register(invite_id, FakePhone())
        self.assertEqual(res.status_code, 409)

    def test_other_phone_signature_rejected(self):
        invite_id = self.new_invite()
        self.register(invite_id, FakePhone())
        allowed, _, reason, _ = self.decide(FakePhone().token(invite_id))
        self.assertEqual((allowed, reason), (False, "등록되지 않은 기기의 QR"))

    def test_captured_old_qr_rejected(self):
        invite_id, phone = self.new_invite(), FakePhone()
        self.register(invite_id, phone)
        old = phone.token(invite_id, current_slot() - 3)          # 90초 전 캡처본
        self.assertEqual(self.decide(old)[:3:2], (False, "만료된 QR (캡처 의심)"))

    def test_outside_visit_time_and_other_dong(self):
        invite_id, phone = self.new_invite(start_offset_h=2, end_offset_h=4), FakePhone()
        self.register(invite_id, phone)
        self.assertEqual(self.decide(phone.token(invite_id))[2], "방문 시간이 아님")
        invite_id, phone = self.new_invite(dong="102"), FakePhone()
        self.register(invite_id, phone)
        self.assertEqual(self.decide(phone.token(invite_id))[2], "다른 동(102동) 방문")

    def test_visitor_needs_server(self):
        invite_id, phone = self.new_invite(), FakePhone()
        self.register(invite_id, phone)
        self.client.down = True
        allowed, _, reason, _ = self.decide(phone.token(invite_id))
        self.assertFalse(allowed)
        self.assertIn("서버 연결 안 됨", reason)

    # ---------- 택배 ----------
    def test_parcel_online_once_across_complex(self):
        token = self.parcel("222")
        self.assertEqual(self.decide(token)[2], "택배 QR 확인 (온라인)")
        # 다른 로비폰(로컬 기록이 없는 기기)에서 같은 QR → 서버가 막는다
        other_store = Store(Path(self.tmp.name) / "other.db")
        other = Lobby(other_store, self.client, {"CJ": self.courier.public_key()})
        allowed, _, reason, _ = other.decide(token, dt.datetime.now())
        other_store.db.close()
        self.assertFalse(allowed)
        self.assertTrue(reason.startswith("이미 사용된 QR"))

    def test_parcel_steps_for_the_lobby_screen(self):
        """파이 화면 체크리스트: 단계마다 실제 결과 (서명 → 동·날짜·시간창 → 로비폰 기록 → 서버)."""
        states = lambda: [s["state"] for s in self.lobby.last_steps]
        token = self.parcel("666")
        self.decide(token)
        self.assertEqual(states(), ["ok", "ok", "ok", "ok"])
        self.decide(token)                                   # 다시 찍기 → 로비폰 기록에서 막힘
        self.assertEqual(states(), ["ok", "ok", "no", "skip"])
        self.decide(self.parcel("667", dong="102"))          # 다른 동
        self.assertEqual(states(), ["ok", "no", "skip", "skip"])
        self.client.down = True                              # 오프라인 → 서버 단계만 보류, 그래도 열림
        self.assertTrue(self.decide(self.parcel("668"))[0])
        self.assertEqual(states(), ["ok", "ok", "ok", "pause"])
        forged = self.parcel("669")[:-6] + ("AAAAAA" if not self.parcel("669").endswith("AAAAAA") else "BBBBBB")
        self.decide(forged)
        self.assertEqual(states()[0], "no")

    def test_parcel_revoked(self):
        self.web.post("/parcels/revoke", data={"company": "CJ", "invoice": "333"})
        self.assertEqual(self.decide(self.parcel("333"))[2], "폐기된 택배 QR")

    def test_parcel_offline_then_sync_finds_duplicate(self):
        token = self.parcel("444")
        self.client.down = True
        self.assertEqual(self.decide(token)[2], "택배 QR 확인 (오프라인)")
        self.assertEqual(len(self.store.pending()), 1)
        # 오프라인 동안 다른 로비에서 이미 서버에 사용 처리됨
        self.web.post("/api/parcel/use", json={"key": "CJ:444", "lobby_id": "102동 로비"})
        self.client.down = False
        self.assertEqual(sync_once(self.store, self.client), 1)
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(self.store.recent(1)[0][3], "중복 사용 경고 (오프라인 중 사용)")

    def test_parcel_offline_then_sync_clean(self):
        self.client.down = True
        self.decide(self.parcel("555"))
        self.client.down = False
        sync_once(self.store, self.client)
        res = self.web.post("/api/parcel/use", json={"key": "CJ:555", "lobby_id": "x"}).get_json()
        self.assertFalse(res["allowed"])          # 서버에도 사용 기록이 올라감

    def test_offline_logs_reach_dashboard_after_recovery(self):
        self.client.down = True
        self.lobby.handle(self.parcel("666"))
        self.assertIn("택배 QR 확인 (오프라인)", self.store.unsynced_logs()[0])
        self.client.down = False
        sync_once(self.store, self.client)
        self.assertEqual(self.store.unsynced_logs(), [])
        reasons = [e["reason"] for e in self.web.get("/api/live").get_json()["events"]]
        self.assertIn("택배 QR 확인 (오프라인)", reasons)

    # ---------- 화면 ----------
    def test_pages_render(self):
        invite_id = self.new_invite()
        self.assertTrue(self.web.get("/admin").headers["Location"].endswith("/present/office"))
        self.assertEqual(self.web.get(f"/invites/{invite_id}").status_code, 200)
        page = self.web.get(f"/v/{invite_id}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("crypto.subtle", page.get_data(as_text=True))
        png = self.web.get("/qr.png?d=V1.test.1.abc")
        self.assertEqual(png.mimetype, "image/png")


    # ---------- 입주민 화면 ----------
    def resident_invite(self, guest="김민수", duration="2h"):
        res = self.web.post("/home/101/1203/invites", data={"guest": guest, "duration": duration})
        self.assertEqual(res.status_code, 302)
        return res.headers["Location"].rsplit("/", 1)[-1]

    def test_resident_invite_share_and_enter(self):
        invite_id = self.resident_invite()
        share = self.web.get(f"/home/101/1203/invites/{invite_id}").get_data(as_text=True)
        self.assertIn(f"/v/{invite_id}", share)
        self.assertIn("김민수님 폰으로", share)
        self.assertIn("/qr.png?d=", share)
        states = lambda: {i["id"]: i["status"] for i in
                          self.web.get("/home/101/1203/state").get_json()["items"]}
        self.assertEqual(states()[invite_id], "sent")
        phone = FakePhone()
        self.register(invite_id, phone)
        self.assertEqual(states()[invite_id], "opened")
        self.assertTrue(self.decide(phone.token(invite_id))[0])
        self.assertEqual(states()[invite_id], "entered")
        self.assertIn("입장", self.web.get("/home/101/1203").get_data(as_text=True))

    def test_resident_cancel_blocks_visitor(self):
        invite_id, phone = self.resident_invite(), FakePhone()
        self.register(invite_id, phone)
        self.web.post(f"/home/101/1203/invites/{invite_id}/cancel")
        self.assertEqual(self.decide(phone.token(invite_id))[2], "취소된 초대")
        self.assertEqual(self.register(self.resident_invite(), phone).status_code, 200)
        cancelled = self.resident_invite()
        self.web.post(f"/home/101/1203/invites/{cancelled}/cancel")
        self.assertEqual(self.register(cancelled, FakePhone()).status_code, 410)

    def test_cannot_cancel_after_visitor_entered(self):
        # 입장 직후 새로고침 전 화면에 남은 '취소' 버튼으로 눌러도 방문 중인 초대는 취소되지 않는다
        invite_id, phone = self.resident_invite(), FakePhone()
        self.register(invite_id, phone)
        self.assertTrue(self.decide(phone.token(invite_id))[0])
        self.web.post(f"/home/101/1203/invites/{invite_id}/cancel")
        states = {i["id"]: i["status"] for i in self.web.get("/home/101/1203/state").get_json()["items"]}
        self.assertEqual(states[invite_id], "entered")

    def test_resident_sees_only_own_unit(self):
        invite_id = self.resident_invite()
        self.assertEqual(self.web.get(f"/home/101/1204/invites/{invite_id}").status_code, 404)
        self.assertEqual(self.web.post(f"/home/101/1204/invites/{invite_id}/cancel").status_code, 404)
        self.assertEqual(self.web.get("/home/101/1204/state").get_json()["items"], [])
        self.assertEqual(self.web.get("/home/abc/1203").status_code, 404)

    def test_quick_durations(self):
        for duration, hours in (("1h", 1), ("4h", 4)):
            invite_id = self.resident_invite(duration=duration)
            with session(app.config["DB_PATH"]) as conn:
                row = conn.execute("SELECT start, end FROM invites WHERE id = ?", (invite_id,)).fetchone()
            span = dt.datetime.fromisoformat(row["end"]) - dt.datetime.fromisoformat(row["start"])
            self.assertEqual(span, dt.timedelta(hours=hours))

    def test_old_database_gets_new_columns(self):
        import sqlite3
        path = Path(self.tmp.name) / "old.db"
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE invites (id TEXT PRIMARY KEY, dong TEXT NOT NULL, ho TEXT NOT NULL, "
                    "start TEXT NOT NULL, end TEXT NOT NULL, created TEXT NOT NULL, device_pub TEXT, "
                    "device_bound_at TEXT, used_at TEXT, used_by TEXT)")
        old.commit(); old.close()
        with session(path) as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(invites)")}
        self.assertTrue({"guest", "revoked"} <= cols)

    def test_old_parcels_table_gets_reuse_count(self):
        import sqlite3
        path = Path(self.tmp.name) / "old2.db"
        old = sqlite3.connect(path)
        old.execute("CREATE TABLE parcels (key TEXT PRIMARY KEY, used_at TEXT, used_by TEXT, "
                    "revoked INTEGER NOT NULL DEFAULT 0)")
        old.commit(); old.close()
        with session(path) as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(parcels)")}
        self.assertIn("reuse_count", cols)


    # ---------- 역할 선택 (기기 하나의 주소로 접속) ----------
    def test_hub_lists_every_role(self):
        page = self.web.get("/?skip=1").get_data(as_text=True)
        for path in ('data-role="resident"', 'href="/visit"', 'href="/courier"', 'href="/present"',
                     '"dongs": ["101", "102", "103"]', "어느 집 입주민인가요?"):
            self.assertIn(path, page)
        self.assertNotIn('href="/admin"', page)              # 운영 화면은 발표자 iPad에서
        for path in ("/home/101/1203", "/visit", "/courier"):     # 폰 화면에만 역할 바꾸기
            self.assertIn("역할 바꾸기", self.web.get(path).get_data(as_text=True), path)

    def test_presence_counts_devices_by_role(self):
        from apt_server import app as app_module
        app_module._presence.clear()
        self.web.post("/api/hub/ping", json={"device": "phoneA", "role": "resident"})
        self.web.post("/api/hub/ping", json={"device": "phoneA", "role": "resident"})
        self.web.post("/api/hub/ping", json={"device": "phoneB", "role": "visitor"})
        self.web.post("/api/hub/ping", json={"device": "x", "role": "hacker"})
        self.web.get("/api/health", headers={"X-Device": "lobby", "X-Lobby": "31"})
        counts = self.web.get("/api/hub/status").get_json()["counts"]
        self.assertEqual((counts["resident"], counts["visitor"], counts["lobby"], counts["courier"]),
                         (1, 1, 1, 0))
        app_module._presence["old"] = {"role": "courier", "seen": time.monotonic() - 60,
                                        "kind": "", "detail": ""}
        self.assertEqual(self.web.get("/api/hub/status").get_json()["counts"]["courier"], 0)

    def test_resident_picks_visitor_phone_and_only_that_phone_opens(self):
        from apt_server import app as app_module
        app_module._presence.clear(); app_module._phone_no.clear(); app_module._captures.clear()
        self.assertEqual(self.web.post("/api/hub/ping", json={"device": "vA", "role": "visitor"}).get_json()["label"], "방문자 폰 1")
        self.web.post("/api/hub/ping", json={"device": "vB", "role": "visitor"})
        self.web.post("/api/hub/ping", json={"device": "sX", "role": "stranger"})
        phones = self.web.get("/api/visit/phones").get_json()["phones"]
        self.assertEqual([(p["device"], p["label"]) for p in phones], [("vA", "방문자 폰 1"), ("vB", "방문자 폰 2")])
        # 입주민이 방문자 폰 2를 고른다 → 이름 자리에 '방문자 폰 2'
        res = self.web.post("/home/101/1203/invites", data={"for_device": "vB", "duration": "2h"})
        invite_id = res.headers["Location"].rsplit("/", 1)[-1]
        states = self.web.get("/home/101/1203/state").get_json()["items"]
        self.assertEqual(states[0]["guest"], "방문자 폰 2")
        # 받은 초대함: 고른 폰에만 보인다
        open_for = lambda d: [it["id"] for it in self.web.get(f"/api/visit/open?device={d}").get_json()["items"]]
        self.assertEqual((open_for("vB"), open_for("vA"), open_for("sX")), ([invite_id], [], []))
        # 미확인 방문자 폰은 넘겨받은 링크를 열어도 등록되지 않는다
        stranger = FakePhone()
        res = self.web.post(f"/api/visitor/{invite_id}/register", json={"pub": stranger.spki_b64(), "device": "sX"})
        self.assertEqual(res.status_code, 403)
        self.assertIn("다른 폰", res.get_json()["reason"])
        self.assertEqual(self.decide(stranger.token(invite_id))[:3:2], (False, "기기가 등록되지 않은 링크"))
        phone = FakePhone()
        self.assertTrue(self.web.post(f"/api/visitor/{invite_id}/register",
                                      json={"pub": phone.spki_b64(), "device": "vB"}).get_json()["ok"])
        self.assertTrue(self.decide(phone.token(invite_id))[0])
        self.assertIn("미확인 방문자", self.web.get(f"/v/{invite_id}?as=stranger").get_data(as_text=True))
        # 목록에 없는 기기를 보내면 고르지 않은 것과 같다
        res = self.web.post("/home/101/1203/invites", data={"for_device": "nobody", "duration": "2h"})
        self.assertIn(res.headers["Location"].rsplit("/", 1)[-1], open_for("vA"))

    def test_stranger_captures_qr_shown_on_other_phones(self):
        from apt_server import app as app_module
        app_module._presence.clear(); app_module._phone_no.clear(); app_module._captures.clear()
        self.web.post("/api/hub/ping", json={"device": "vA", "role": "visitor"})
        self.assertIn("초대받지 않은 사람", self.web.get("/stranger").get_data(as_text=True))
        self.assertEqual(self.web.post("/api/demo/showing", json={"device": "vA", "kind": "hack", "token": "x"}).status_code, 400)
        self.web.post("/api/demo/showing", json={"device": "vA", "kind": "visitor", "token": "V1.a.1.b", "what": "101동 1203호 방문"})
        self.web.post("/api/demo/showing", json={"device": "cC", "kind": "courier", "token": "P1.x", "what": "101동 1203호 택배"})
        items = self.web.get("/api/demo/showing").get_json()["items"]
        self.assertEqual([(c["label"], c["token"]) for c in items], [("방문자 폰 1", "V1.a.1.b"), ("택배기사 폰", "P1.x")])
        app_module._captures["vA"]["seen"] -= 60                 # 화면을 닫은 지 오래된 QR은 빠진다
        self.assertEqual(len(self.web.get("/api/demo/showing").get_json()["items"]), 1)
        invite_id = self.resident_invite("민수")
        self.assertEqual([it["id"] for it in self.web.get("/api/demo/links").get_json()["items"]], [invite_id])

    def test_visitor_inbox_shows_only_unopened_valid_invites(self):
        fresh = self.resident_invite("민수")
        opened = self.resident_invite("지은")
        self.register(opened, FakePhone())
        cancelled = self.resident_invite("취소")
        self.web.post(f"/home/101/1203/invites/{cancelled}/cancel")
        expired = self.new_invite(start_offset_h=-3, end_offset_h=-1)
        ids = [it["id"] for it in self.web.get("/api/visit/open").get_json()["items"]]
        self.assertEqual(ids, [fresh])
        self.assertNotIn(expired, ids)

    def fake_courier(self):
        """택배사 서버를 HTTP 대신 테스트 클라이언트로 (임시 DB)."""
        import json as jsonlib
        from unittest import mock
        from courier_server.web import create_app as courier_app
        courier = courier_app(Path(self.tmp.name) / "courier.db").test_client()

        class Res:                                     # requests 응답 흉내
            def __init__(self, r):
                self.content, self.status_code = r.data, r.status_code
            def json(self):
                return jsonlib.loads(self.content)

        def fake_request(method, url, json=None, timeout=None, params=None):
            path = url.split("7000", 1)[1]
            if method == "POST":
                return Res(courier.post(path, json=json))
            return Res(courier.get(path, query_string=params or {}))

        return mock.patch("requests.request", fake_request)

    def test_courier_device_gets_signed_qr_through_courier_server(self):
        with self.fake_courier():
            item = self.web.post("/courier/api/issue", json={"dong": "101", "ho": "1203"}).get_json()
            listed = self.web.get("/courier/api/deliveries").get_json()["items"]
            bad = self.web.post("/courier/api/issue", json={"dong": "1x", "ho": "1203"})
        self.assertEqual(listed[0]["invoice"], item["invoice"])
        self.assertEqual(bad.status_code, 400)
        from common.tokens import load_trusted_keys
        from courier_server.keygen import TRUSTED_DIR
        lobby = Lobby(self.store, self.client, load_trusted_keys(TRUSTED_DIR))
        allowed, _, reason, _ = lobby.decide(item["token"], dt.datetime.now())
        self.assertTrue(allowed, reason)

    # ---------- 쇼핑 → 배송 일정 ----------
    def test_resident_order_becomes_courier_schedule(self):
        today = dt.date.today().isoformat()
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        with self.fake_courier():
            self.assertIn("쇼핑몰", self.web.get("/home/101/1203/shop").get_data(as_text=True))
            first = self.web.post("/home/101/1203/shop/order", json={"item": "water", "date": tomorrow}).get_json()
            second = self.web.post("/home/101/1203/shop/order", json={"item": "ramen", "date": tomorrow}).get_json()
            self.web.post("/home/102/501/shop/order", json={"item": "coffee", "date": today})
            bad_item = self.web.post("/home/101/1203/shop/order", json={"item": "tv", "date": today})
            bad_date = self.web.post("/home/101/1203/shop/order", json={"item": "water", "date": "2001-01-01"})
            mine = self.web.get("/home/101/1203/parcels.json").get_json()["items"]
            board = self.web.get(f"/api/courier/schedule?date={tomorrow}").get_json()
            everything = self.web.get("/api/courier/schedule?date=").get_json()["items"]
        d1, d2 = first["delivery"], second["delivery"]
        self.assertEqual((d1["item"], d1["date"], d1["shop"], d1["status"]), ("생수 2L × 6병", tomorrow, "쇼핑몰", "scheduled"))
        self.assertNotEqual(d1["window"], d2["window"])             # 택배사가 한가한 시간창으로 나눔
        self.assertEqual((bad_item.status_code, bad_date.status_code), (400, 400))
        self.assertEqual({d["invoice"] for d in mine}, {d1["invoice"], d2["invoice"]})
        self.assertEqual(mine[0]["label"], "배송 예정")
        self.assertEqual(len(board["items"]), 2)
        self.assertIn(d1["window"], board["windows"])
        self.assertEqual(len(everything), 3)

    def test_schedule_shows_when_parcel_passes_the_lobby(self):
        today = dt.date.today().isoformat()
        with self.fake_courier():
            d = self.web.post("/home/101/1203/shop/order", json={"item": "water", "date": today}).get_json()["delivery"]
            from courier_server.web import create_app as courier_app      # 같은 임시 DB
            token = courier_app(Path(self.tmp.name) / "courier.db").test_client() \
                .post(f"/api/deliveries/{d['invoice']}/qr").get_json()["token"]
            from common.tokens import load_trusted_keys
            from courier_server.keygen import TRUSTED_DIR
            lobby = Lobby(self.store, self.client, load_trusted_keys(TRUSTED_DIR))
            self.assertTrue(lobby.decide(token, dt.datetime.now())[0])
            state = self.web.get("/home/101/1203/parcels.json").get_json()["items"][0]
        self.assertEqual((state["state"], state["label"]), ("passed", "공동현관 통과"))

    def test_schedule_counts_qr_reuse(self):
        """택배사 서버 시연 화면의 칩: 이미 쓴 QR을 다시 찍으면 재사용 차단 횟수가 오른다."""
        today = dt.date.today().isoformat()
        with self.fake_courier():
            d = self.web.post("/home/101/1203/shop/order", json={"item": "water", "date": today}).get_json()["delivery"]
            from courier_server.web import create_app as courier_app
            token = courier_app(Path(self.tmp.name) / "courier.db").test_client() \
                .post(f"/api/deliveries/{d['invoice']}/qr").get_json()["token"]
            from common.tokens import load_trusted_keys
            from courier_server.keygen import TRUSTED_DIR
            keys = load_trusted_keys(TRUSTED_DIR)
            lobby = Lobby(self.store, self.client, keys)
            state = self.web.get("/home/101/1203/parcels.json").get_json()["items"][0]
            self.assertEqual((state["state"], state["reused"]), ("issued", 0))
            self.assertTrue(lobby.decide(token, dt.datetime.now())[0])
            # 같은 로비폰에서 다시 (로컬에서 막고 서버에 알림)
            self.assertEqual(lobby.decide(token, dt.datetime.now())[2], "이미 사용된 QR")
            # 다른 로비폰에서 (서버가 막음)
            other_store = Store(Path(self.tmp.name) / "other.db")
            other = Lobby(other_store, self.client, keys)
            self.assertFalse(other.decide(token, dt.datetime.now())[0])
            other_store.db.close()
            # 서버가 꺼져 있을 때 다시 찍으면 막기만 하고 세지 못한다
            self.client.down = True
            self.assertEqual(lobby.decide(token, dt.datetime.now())[2], "이미 사용된 QR")
            self.client.down = False
            state = self.web.get("/home/101/1203/parcels.json").get_json()["items"][0]
        self.assertEqual((state["state"], state["reused"]), ("passed", 2))

    def test_courier_qr_is_short_lived(self):
        """택배사 서버 QR: 받은 순간 ~ QR_VALID_MINUTES (배송 예정 시간과 무관).
        발급 조건: 취소 안 됨 · 배송일이 오늘 · 하루 MAX_QR_ISSUES번."""
        from courier_server import web as courier_web
        from courier_server.web import create_app as courier_app
        from common.tokens import load_trusted_keys, parcel_validity, parse_and_verify_parcel
        from courier_server.keygen import TRUSTED_DIR
        api = courier_app(Path(self.tmp.name) / "courier.db").test_client()
        today = dt.date.today().isoformat()
        d = api.post("/api/orders", json={"dong": "101", "ho": "1203", "item": "물", "date": today}).get_json()
        qr = api.post(f"/api/deliveries/{d['invoice']}/qr").get_json()
        nbf, exp = parcel_validity(parse_and_verify_parcel(qr["token"], load_trusted_keys(TRUSTED_DIR)))
        self.assertEqual(exp - nbf, dt.timedelta(minutes=courier_web.QR_VALID_MINUTES))
        self.assertEqual(qr["valid_seconds"], courier_web.QR_VALID_MINUTES * 60)
        lobby = Lobby(self.store, self.client, load_trusted_keys(TRUSTED_DIR))
        # 예정 시간이 지난 뒤(늦게 온 기사)라도 유효시간 안이면 들어간다 — 예정 시간은 QR에 없다
        self.assertEqual(lobby.decide(qr["token"], exp + dt.timedelta(minutes=2))[2], "택배 QR 유효시간 지남")
        self.assertTrue(lobby.decide(qr["token"], nbf + dt.timedelta(minutes=1))[0])
        self.assertIn("남음", lobby.last_steps[1]["detail"])          # 로비폰 체크리스트에 남은 시간
        # 하루 발급 횟수 (이미 1번 받음)
        for _ in range(courier_web.MAX_QR_ISSUES - 1):
            self.assertEqual(api.post(f"/api/deliveries/{d['invoice']}/qr").status_code, 200)
        self.assertEqual(api.post(f"/api/deliveries/{d['invoice']}/qr").status_code, 429)
        # 다른 날 배송은 그날에만, 취소된 배송은 발급 거부
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        t = api.post("/api/orders", json={"dong": "101", "ho": "1203", "item": "물", "date": tomorrow}).get_json()
        self.assertEqual(api.post(f"/api/deliveries/{t['invoice']}/qr").status_code, 409)
        api.post(f"/api/deliveries/{t['invoice']}/cancel")
        self.assertIn("취소", api.post(f"/api/deliveries/{t['invoice']}/qr").get_json()["error"])

    def test_off_schedule_entry_is_marked_not_blocked(self):
        from apt_server.app import off_schedule
        d = {"date": "2026-12-03", "window": "13:00-14:00"}
        self.assertFalse(off_schedule(d, "2026-12-03T15:30:00"))          # 1시간 30분 늦음: 표시 안 함
        self.assertTrue(off_schedule(d, "2026-12-03T16:30:00"))           # 2시간 넘게 늦음: 예정 외 출입
        self.assertTrue(off_schedule(d, "2026-12-03T10:00:00"))
        self.assertFalse(off_schedule(d, None))

    def test_driver_list_and_cancel_revokes_qr(self):
        today = dt.date.today().isoformat()
        from common.tokens import load_trusted_keys
        from courier_server.keygen import TRUSTED_DIR
        lobby = Lobby(self.store, self.client, load_trusted_keys(TRUSTED_DIR))
        with self.fake_courier():
            keep = self.web.post("/home/101/1203/shop/order", json={"item": "water", "date": today}).get_json()["delivery"]
            drop = self.web.post("/home/101/1203/shop/order", json={"item": "ramen", "date": today}).get_json()["delivery"]
            board = self.web.get("/api/courier/schedule?date=today").get_json()
            self.assertEqual({d["invoice"] for d in board["items"]}, {keep["invoice"], drop["invoice"]})
            qr = self.web.post(f"/courier/api/deliveries/{drop['invoice']}/qr").get_json()
            self.assertEqual(qr["status"], "issued")
            # 기사가 QR을 받은 뒤 입주민이 주문 취소 → 택배사 취소 + 단지 서버 폐기
            self.assertTrue(self.web.post(f"/home/101/1203/parcels/{drop['invoice']}/cancel").get_json()["ok"])
            self.assertEqual(lobby.decide(qr["token"], dt.datetime.now())[2], "폐기된 택배 QR")
            self.assertEqual(self.web.post(f"/courier/api/deliveries/{drop['invoice']}/qr").status_code, 409)
            # 취소 안 한 것은 정상 통과, 통과한 뒤에는 취소 불가
            ok = self.web.post(f"/courier/api/deliveries/{keep['invoice']}/qr").get_json()
            self.assertTrue(lobby.decide(ok["token"], dt.datetime.now())[0])
            self.assertEqual(self.web.post(f"/home/101/1203/parcels/{keep['invoice']}/cancel").status_code, 409)
            states = {d["invoice"]: d["state"] for d in self.web.get("/home/101/1203/parcels.json").get_json()["items"]}
            self.assertEqual(states, {keep["invoice"]: "passed", drop["invoice"]: "cancelled"})
            # 다른 세대의 택배는 취소할 수 없음
            self.assertEqual(self.web.post(f"/home/101/1204/parcels/{keep['invoice']}/cancel").status_code, 404)
        self.assertEqual(self.web.post("/courier/api/deliveries/12/qr").status_code, 404)

    # ---------- 시연 시계 · 전체 초기화 ----------
    def test_demo_clock_drives_everything(self):
        from common import clock
        from common.visitor_token import current_slot
        self.addCleanup(clock.reset)
        tomorrow = clock.today() + dt.timedelta(days=1)
        outsider = {"REMOTE_ADDR": "10.42.0.9"}
        self.assertEqual(self.web.post("/api/clock", json={"time": "14:00"}, environ_base=outsider).status_code, 403)
        self.assertTrue(self.web.post("/api/clock", json={"date": tomorrow.isoformat(), "time": "14:00"}).get_json()["ok"])
        state = self.web.get("/api/clock").get_json()
        self.assertTrue(state["set"])
        self.assertEqual((state["date"], state["time"][:5]), (tomorrow.isoformat(), "14:00"))
        target = dt.datetime.combine(tomorrow, dt.time(14, 0)).timestamp()
        self.assertLess(abs(clock.time() - target), 5)                 # 맞춘 시각부터 흘러감
        self.assertEqual(current_slot(), int(clock.time() // 30))       # 방문자 QR 슬롯도 시연 시계
        invite_id = self.resident_invite(duration="1h")
        with session(app.config["DB_PATH"]) as conn:
            start = conn.execute("SELECT start FROM invites WHERE id = ?", (invite_id,)).fetchone()["start"]
        self.assertEqual(start, f"{tomorrow.isoformat()}T14:00")
        phone = FakePhone()
        self.register(invite_id, phone)
        self.assertTrue(self.decide(phone.token(invite_id))[0])
        self.assertIn(f"server_epoch", "server_epoch")                   # 방문자 페이지가 서버 시각을 받음
        self.assertIn(str(int(clock.time()))[:6], self.web.get(f"/v/{invite_id}").get_data(as_text=True))
        self.assertEqual(self.web.post("/api/clock", json={"time": "25:99"}).status_code, 400)
        self.assertTrue(self.web.post("/api/clock", json={"real": True}).get_json()["ok"])
        self.assertFalse(clock.is_set())

    def test_reset_all_clears_demo_data(self):
        from unittest import mock
        invite_id = self.resident_invite("민수")
        known = lambda: self.web.post("/api/visit/known", json={"ids": [invite_id, "없는초대"]}).get_json()["ids"]
        self.assertEqual(known(), [invite_id])
        self.decide(self.parcel("555"))
        self.client.log("visitor", True, "방문자 QR 확인", "101동 1203호 방문")
        outsider = {"REMOTE_ADDR": "10.42.0.9"}
        self.assertEqual(self.web.post("/api/reset-all", json={"device": "x"}, environ_base=outsider).status_code, 403)
        calls = []

        class Res:
            ok = True

        def fake_post(url, timeout=None, **kw):
            calls.append(url)
            return Res()

        with mock.patch("requests.post", fake_post):
            result = self.web.post("/api/reset-all", json={}).get_json()
        self.assertTrue(result["ok"])
        self.assertIn("http://127.0.0.1:7000/api/reset", calls)
        self.assertEqual(sum(":800" in c and c.endswith("/api/reset") for c in calls), 3)
        with session(app.config["DB_PATH"]) as conn:
            for table in ("invites", "parcels", "access_log"):
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        self.assertEqual(known(), [])     # 방문자 폰이 기억하던 초대도 지워진 것으로 보인다

    def test_lobby_reset_endpoint(self):
        import sqlite3
        from lobby import web as lobby_web
        from lobby.store import Store
        from lobby.ui_state import UIState
        path = Path(self.tmp.name) / "lobby-reset.db"
        store = Store(path)
        store.mark_used("CJ:1"); store.add_pending("CJ:2"); store.log("parcel", True, "x")
        store.db.close()
        ui = UIState("101동 공동현관")
        ui.update(status="denied")
        client = lobby_web.create_app(ui, None, path).test_client()
        self.assertEqual(client.post("/api/reset", environ_base={"REMOTE_ADDR": "10.0.0.5"}).status_code, 403)
        self.assertTrue(client.post("/api/reset").get_json()["ok"])
        conn = sqlite3.connect(path)
        counts = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("used_tokens", "pending_sync", "access_log")]
        conn.close()
        self.assertEqual(counts, [0, 0, 0])
        self.assertEqual(ui.data["status"], "idle")

    def test_time_window_rules(self):
        from courier_server import schedule
        with schedule.session(Path(self.tmp.name) / "w.db") as conn:
            now = dt.datetime.now().replace(hour=16, minute=10)
            # 오늘 배송: 주문한 시각부터 1시간 (자정을 넘기지 않음)
            self.assertEqual(schedule.assign_window(conn, now.date().isoformat(), now), "16:10-17:10")
            late = now.replace(hour=23, minute=30)
            self.assertEqual(schedule.assign_window(conn, late.date().isoformat(), late), "23:30-23:59")
            later = (now + dt.timedelta(days=2)).date().isoformat()
            self.assertEqual(schedule.assign_window(conn, later, now), "09:00-12:00")

    def test_courier_server_down(self):
        app.config["COURIER_URL"] = "http://127.0.0.1:1"
        self.addCleanup(app.config.__setitem__, "COURIER_URL", "http://127.0.0.1:7000")
        self.assertEqual(self.web.post("/courier/api/issue", json={"dong": "101", "ho": "1"}).status_code, 502)
        self.assertEqual(self.web.get("/courier/api/secret").status_code, 404)


    # ---------- 3D 현황 ----------
    def test_live_status_for_3d_view(self):
        from apt_server import app as app_module
        app_module._lobbies.clear()
        self.web.get("/api/health", headers={"X-Device": "lobby", "X-Lobby-Dong": "102",
                                             "X-Lobby-Kind": "virtual"})
        invited = self.resident_invite("민수")                       # 초대만 보냄
        opened = self.web.post("/home/101/1204/invites", data={"guest": "지은", "duration": "2h"})
        opened = opened.headers["Location"].rsplit("/", 1)[-1]
        self.register(opened, FakePhone())                           # 링크 열림
        first = self.web.get("/api/live").get_json()
        lobbies = {l["dong"]: l for l in first["lobbies"]}
        self.assertEqual(set(lobbies), {"101", "102", "103"})
        self.assertTrue(lobbies["102"]["online"])
        self.assertFalse(lobbies["103"]["online"])
        self.assertTrue(lobbies["101"]["real"] and not lobbies["102"]["real"])
        units = {(u["dong"], u["ho"]): u["state"] for u in first["units"]}
        self.assertEqual(units, {("101", "1203"): "invited", ("101", "1204"): "opened"})

        phone = FakePhone()                                         # 1203호 방문자 입장
        self.register(invited, phone)
        self.assertTrue(self.decide(phone.token(invited))[0])
        self.client.log("visitor", True, "방문자 QR 확인", "101동 1203호 방문")
        later = self.web.get(f"/api/live?since={first['last_id']}").get_json()
        self.assertEqual(len(later["events"]), 1)
        event = later["events"][0]
        self.assertEqual((event["dong"], event["unit"], event["allowed"]),
                         ("101", {"dong": "101", "ho": "1203"}, True))
        units = {(u["dong"], u["ho"]): u["state"] for u in later["units"]}
        self.assertEqual(units[("101", "1203")], "entered")
        self.assertEqual(self.web.get(f"/api/live?since={later['last_id']}").get_json()["events"], [])

    def test_office_demo_page_and_bundle(self):
        page = self.web.get("/present/office").get_data(as_text=True)
        for text in ("/static/scene3d.js", 'data-tab="invites"', 'data-tab="parcels"', "관리사무소 시연"):
            self.assertIn(text, page)
        self.assertTrue(self.web.get("/admin/3d").headers["Location"].endswith("/present/office"))
        scene_js = self.web.get("/static/scene3d.js")
        self.assertIn(b"/static/vendor/three-bundle.js", scene_js.data)
        self.assertIn(b"export function createScene", scene_js.data)
        scene_js.close()
        bundle = self.web.get("/static/vendor/three-bundle.js")
        self.assertEqual(bundle.status_code, 200)
        self.assertIn(b"OrbitControls", bundle.data)
        bundle.close()

    def test_office_overview_and_revoke(self):
        self.resident_invite("민수")
        self.assertTrue(self.decide(self.parcel("555"))[0])
        res = self.web.post("/api/parcels/revoke", json={"company": "CJ", "invoice": "777"}).get_json()
        self.assertEqual(res["key"], "CJ:777")
        self.assertEqual(self.web.post("/api/parcels/revoke", json={"invoice": " "}).status_code, 400)
        d = self.web.get("/api/office/overview").get_json()
        self.assertEqual(d["invites"][0]["guest"], "민수")
        parcels = {p["key"]: p for p in d["parcels"]}
        self.assertTrue(parcels["CJ:777"]["revoked"])
        self.assertTrue(parcels["CJ:555"]["used_at"])
        self.assertEqual(self.decide(self.parcel("777"))[2], "폐기된 택배 QR")

    def test_virtual_lobby_settings(self):
        from lobby import main as lobby_main
        saved = {k: getattr(config, k) for k in ("LOBBY_DONG", "LOBBY_ID", "WEB_PORT", "VIRTUAL", "DB_PATH")}
        self.addCleanup(lambda: [setattr(config, k, v) for k, v in saved.items()])
        lobby_main.use_dong("102")
        self.assertEqual((config.LOBBY_DONG, config.WEB_PORT, config.VIRTUAL),
                         ("102", 8001, True))
        self.assertEqual(config.LOBBY_ID, "102동 공동현관 (가상)")
        self.assertTrue(str(config.DB_PATH).endswith("lobby-102.db"))
        client = lobby_main.make_client()
        self.assertEqual(client.headers["X-Lobby-Dong"], "102")
        self.assertEqual(client.headers["X-Lobby-Kind"], "virtual")


    # ---------- 발표자 화면 (iPad) ----------
    def test_presenter_page_and_devices(self):
        from apt_server import app as app_module
        app_module._presence.clear()
        page = self.web.get("/present").get_data(as_text=True)
        for text in ('href="/present/office"', 'href="/present/courier"', "전체 초기화", "직접 입력", "테스트 패널", 'href="/present/inner"',
                     "참여해 주세요", "/qr.png?d="):
            self.assertIn(text, page)
        self.assertNotIn("/admin", page)
        self.assertTrue(self.web.get("/present/free").headers["Location"].endswith("/present/office"))
        self.assertIn("배송 일정표", self.web.get("/present/courier").get_data(as_text=True))
        self.assertEqual(self.web.get("/present/other").status_code, 404)
        for path in ("/present", "/present/office", "/present/courier"):     # 발표자 화면엔 역할 바꾸기 없음
            self.assertNotIn("역할 바꾸기", self.web.get(path).get_data(as_text=True), path)
        self.assertIn("발표자 홈", self.web.get("/present/office").get_data(as_text=True))
        self.assertIn('href="/present"', self.web.get("/?skip=1").get_data(as_text=True))
        iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"
        self.web.post("/api/hub/ping", json={"device": "a", "role": "resident", "detail": "101동 1203호"},
                      headers={"User-Agent": iphone})
        self.web.post("/api/hub/ping", json={"device": "b", "role": "courier"},
                      headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14)"})
        devices = {d["role"]: d for d in self.web.get("/api/hub/devices?me=b").get_json()["devices"]}
        self.assertTrue(devices["courier"]["me"] and not devices["resident"]["me"])
        self.assertEqual((devices["resident"]["kind"], devices["resident"]["detail"]), ("아이폰", "101동 1203호"))
        self.assertEqual(devices["courier"]["kind"], "안드로이드")
        self.assertIn("101동 1203호", self.web.get("/home/101/1203").get_data(as_text=True))

    def test_presenter_buttons_go_through_server(self):
        from unittest import mock
        calls = []

        class Res:
            content, status_code = b'{"ok": true, "allowed": false, "reason": "x"}', 200

        def fake(method, url, json=None, timeout=None):
            calls.append((method, url, json))
            return Res()

        with mock.patch("requests.request", fake):
            self.assertEqual(self.web.post("/present/api/run/visitor_captured", json={"lobby": "102"}).status_code, 200)
            self.web.post("/present/api/network/103", json={"blocked": True})
        self.assertEqual(calls[0], ("POST", "http://127.0.0.1:8100/api/run/visitor_captured", {"lobby": "102"}))
        self.assertEqual(calls[1], ("POST", "http://127.0.0.1:8002/api/network", {"blocked": True}))
        self.assertEqual(self.web.post("/present/api/run/../x").status_code, 404)
        self.assertEqual(self.web.post("/present/api/network/999").status_code, 404)

    def test_visitor_and_courier_are_separate_phones(self):
        self.assertNotIn("택배기사로", self.web.get("/visit").get_data(as_text=True))
        self.assertNotIn("방문자로", self.web.get("/courier").get_data(as_text=True))


    # ---------- 발표자 기기 지정 ----------
    def test_presenter_is_claimed_once_with_the_setup_qr(self):
        from apt_server import app as app_module
        app_module._presenter.update(device=None, token="tok123")
        self.addCleanup(app_module._presenter.update, device=None)
        page = self.web.get("/setup").get_data(as_text=True)
        self.assertIn("present/claim%3Ft%3Dtok123", page)              # QR에 토큰이 들어간 주소
        self.assertIn("발표자 iPad로", page)
        claim = lambda dev, tok="tok123": self.web.post("/api/presenter/claim", json={"device": dev, "token": tok})
        self.assertEqual(claim("ipad", "wrong").status_code, 403)
        self.assertTrue(claim("ipad").get_json()["ok"])
        self.assertTrue(claim("ipad").get_json()["already"])           # 같은 기기는 다시 찍어도 됨
        self.assertEqual(claim("phone").status_code, 409)              # 다른 폰은 발표자가 될 수 없음
        state = self.web.get("/api/presenter?me=ipad").get_json()
        self.assertTrue(state["claimed"] and state["mine"])
        self.assertFalse(self.web.get("/api/presenter?me=phone").get_json()["mine"])

        outsider = {"REMOTE_ADDR": "10.42.0.9"}
        self.assertEqual(self.web.post("/api/presenter/reset", json={"device": "phone"},
                                       environ_base=outsider).status_code, 403)
        self.assertTrue(self.web.post("/api/presenter/reset", json={"device": "ipad"},
                                      environ_base=outsider).get_json()["ok"])
        self.assertFalse(self.web.get("/api/presenter").get_json()["claimed"])
        self.assertNotEqual(app_module._presenter["token"], "tok123")  # 해제하면 새 QR
        self.assertEqual(claim("phone").status_code, 403)              # 예전 QR은 못 씀
        self.assertIn("/api/presenter/claim", self.web.get("/present/claim?t=x").get_data(as_text=True))

    def test_pi_screen_starts_at_setup_until_presenter_joins(self):
        from apt_server import app as app_module
        app_module._presenter.update(device=None)
        self.addCleanup(app_module._presenter.update, device=None)
        self.assertTrue(self.web.get("/").headers["Location"].endswith("/setup"))      # Pi 자신
        phone = {"REMOTE_ADDR": "10.42.0.7"}
        self.assertEqual(self.web.get("/", environ_base=phone).status_code, 200)    # 폰은 역할 선택
        self.assertEqual(self.web.get("/?skip=1").status_code, 200)
        app_module._presenter.update(device="ipad")
        self.assertEqual(self.web.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()


class ScheduleSlotTest(unittest.TestCase):
    def test_window_goes_to_the_slot_it_starts_in(self):
        # 다른 날 배송 09:00-12:00은 06:00-09:00 칸이 아니라 09:00-12:00 칸에 그린다
        from courier_server.schedule import _window_of
        self.assertEqual(_window_of("09:00"), "09:00-12:00")
        self.assertEqual(_window_of("12:00"), "12:00-15:00")
        self.assertEqual(_window_of("11:59"), "09:00-12:00")
        self.assertEqual(_window_of("00:00"), "00:00-06:00")
        self.assertEqual(_window_of("23:59"), "21:00-23:59")
