"""토큰 서명·검증 테스트.   python3 -m unittest -v"""
import datetime as dt
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from common.tokens import (
    TokenError,
    b64u_encode,
    check_parcel_rules,
    make_parcel_token,
    parse_and_verify_parcel,
)
from lobby.verify_cli import tamper

NOW = dt.datetime(2026, 11, 25, 10, 0)


class ParcelTokenTest(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.trusted = {"CJ": self.key.public_key()}
        self.token = make_parcel_token(self.key, "CJ", "101", "1203", "1234567890",
                                       not_before=NOW - dt.timedelta(minutes=2))

    def assertRejected(self, func, reason):
        with self.assertRaises(TokenError) as ctx:
            func()
        self.assertEqual(ctx.exception.reason, reason)

    def test_valid_token_passes(self):
        payload = parse_and_verify_parcel(self.token, self.trusted)
        check_parcel_rules(payload, NOW, "101")
        self.assertEqual(payload["h"], "1203")

    def test_tampered_token_rejected(self):
        self.assertRejected(lambda: parse_and_verify_parcel(tamper(self.token), self.trusted),
                            "서명 불일치 (위조 의심)")

    def test_unknown_company_rejected(self):
        other = Ed25519PrivateKey.generate()
        token = make_parcel_token(other, "XX", "101", "1203", "1", not_before=NOW)
        self.assertRejected(lambda: parse_and_verify_parcel(token, self.trusted),
                            "등록되지 않은 택배사")

    def test_forged_with_other_key_rejected(self):
        other = Ed25519PrivateKey.generate()
        token = make_parcel_token(other, "CJ", "101", "1203", "1", not_before=NOW)
        self.assertRejected(lambda: parse_and_verify_parcel(token, self.trusted),
                            "서명 불일치 (위조 의심)")

    def test_rules(self):
        payload = parse_and_verify_parcel(self.token, self.trusted)
        self.assertRejected(lambda: check_parcel_rules(payload, NOW, "102"),
                            "다른 동(101동) 택배")
        self.assertRejected(lambda: check_parcel_rules(payload, NOW + dt.timedelta(days=1), "101"),
                            "택배 QR 유효시간 지남")

    def test_validity_is_received_moment_plus_minutes(self):
        """QR 안의 유일한 시간: 받은 순간 ~ N분. 시계 오차 60초는 허용. 예정 시간은 QR에 없다."""
        token = make_parcel_token(self.key, "CJ", "101", "1203", "9", not_before=NOW, minutes=10)
        payload = parse_and_verify_parcel(token, self.trusted)
        self.assertNotIn("w", payload)
        check_parcel_rules(payload, NOW + dt.timedelta(minutes=10, seconds=59), "101")
        check_parcel_rules(payload, NOW - dt.timedelta(seconds=59), "101")
        self.assertRejected(lambda: check_parcel_rules(payload, NOW + dt.timedelta(minutes=11, seconds=1), "101"),
                            "택배 QR 유효시간 지남")
        self.assertRejected(lambda: check_parcel_rules(payload, NOW - dt.timedelta(minutes=2), "101"),
                            "택배 QR 유효시간 전")
        self.assertRejected(lambda: parse_and_verify_parcel(tamper(token), self.trusted), "서명 불일치 (위조 의심)")
        # 자정을 넘는 QR도 유효시간 안이면 된다 (23:55에 받은 QR)
        late = dt.datetime(2026, 11, 25, 23, 55)
        payload = parse_and_verify_parcel(make_parcel_token(self.key, "CJ", "101", "1203", "8", not_before=late), self.trusted)
        check_parcel_rules(payload, late + dt.timedelta(minutes=8), "101")

    def test_old_window_only_token_rejected(self):
        """예전 형식(시간창만 있고 유효시간이 없는 QR)은 예외 없이 거부."""
        import json
        body = json.dumps({"v": 1, "c": "CJ", "d": "101", "h": "1203", "dt": "2026-11-25",
                           "w": "00:00-23:59", "inv": "1"}, separators=(",", ":")).encode()
        old = "P1." + b64u_encode(body + self.key.sign(body))
        payload = parse_and_verify_parcel(old, self.trusted)
        self.assertRejected(lambda: check_parcel_rules(payload, NOW, "101"), "유효시간 없는 택배 QR")

    def test_garbage_rejected(self):
        self.assertRejected(lambda: parse_and_verify_parcel("P1.AAAA", self.trusted),
                            "QR 내용이 너무 짧음")
        junk = "P1." + b64u_encode(b"x" * 100)
        self.assertRejected(lambda: parse_and_verify_parcel(junk, self.trusted),
                            "QR 내용을 해석할 수 없음")


if __name__ == "__main__":
    unittest.main()
