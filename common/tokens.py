"""택배 QR 토큰: 만들기(택배사 서버)와 검증(로비폰).

형식:  "P1." + base64url( JSON 본문 + Ed25519 서명 64바이트 )
본문 예: {"v":2,"c":"CJ","d":"101","h":"1203","dt":"2026-12-03",
         "nbf":"2026-12-03T13:17:40","exp":"2026-12-03T13:27:40","inv":"1234567890"}

유효시간(nbf~exp)은 QR 안에 서명된 단 하나의 시간 규칙이다: 기사가 들어가기 직전에 받은 순간부터 N분.
배송 예정 시간(1시간)은 입주민 안내일 뿐 QR에 넣지 않는다 (늦게 온 기사가 못 들어가 택배가 밖에 놓이지 않게).
취소된 배송은 택배사 서버가 발급을 거부하고, 받은 뒤 취소돼도 빈틈은 최대 N분이다.
근거: docs/QUESTION_PARCEL_WINDOW.md · docs/ANSWER_PARCEL_WINDOW.md
"""
import base64
import datetime as dt
import json
from pathlib import Path

from common import clock

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

PARCEL_PREFIX = "P1."
VISITOR_PREFIX = "V1."
SIG_LEN = 64


class TokenError(Exception):
    """검증 실패. reason은 화면·기록에 그대로 쓰는 한국어 사유."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------- 키 ----------

def load_private_key(path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Ed25519 개인키가 아닙니다")
    return key


def load_trusted_keys(directory) -> dict:
    """허용 택배사 목록: <회사코드>.pub 파일들을 {회사코드: 공개키}로 읽는다."""
    keys = {}
    for path in sorted(Path(directory).glob("*.pub")):
        key = serialization.load_pem_public_key(path.read_bytes())
        if isinstance(key, Ed25519PublicKey):
            keys[path.stem] = key
    return keys


# ---------- 만들기 (택배사 서버) ----------

VALID_MINUTES = 10          # 기본 유효시간 (택배사 서버는 QR_VALID_MINUTES로 바꾼다. 실제 권장 5분)


def make_parcel_token(private_key: Ed25519PrivateKey, company: str, dong: str, ho: str, invoice: str,
                      not_before: dt.datetime | None = None, expires: dt.datetime | None = None,
                      minutes: float = VALID_MINUTES) -> str:
    """택배 QR. 유효시간 = not_before(기본: 지금) ~ expires(기본: not_before + minutes)."""
    nbf = (not_before or clock.now()).replace(microsecond=0)
    exp = (expires or nbf + dt.timedelta(minutes=minutes)).replace(microsecond=0)
    payload = {"v": 2, "c": company, "d": dong, "h": ho, "dt": nbf.date().isoformat(),
               "nbf": nbf.isoformat(), "exp": exp.isoformat(), "inv": invoice}
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = private_key.sign(body)
    return PARCEL_PREFIX + b64u_encode(body + signature)


# ---------- 검증 (로비폰) ----------

def parse_and_verify_parcel(token: str, trusted_keys: dict) -> dict:
    """서명까지 확인한 본문(dict)을 돌려준다. 실패하면 TokenError."""
    if not token.startswith(PARCEL_PREFIX):
        raise TokenError("택배 QR 형식이 아님")
    try:
        raw = b64u_decode(token[len(PARCEL_PREFIX):])
    except Exception:
        raise TokenError("QR 내용을 해석할 수 없음")
    if len(raw) <= SIG_LEN:
        raise TokenError("QR 내용이 너무 짧음")
    body, signature = raw[:-SIG_LEN], raw[-SIG_LEN:]
    try:
        payload = json.loads(body)
    except Exception:
        raise TokenError("QR 내용을 해석할 수 없음")
    if not isinstance(payload, dict):
        raise TokenError("QR 내용을 해석할 수 없음")

    key = trusted_keys.get(payload.get("c"))
    if key is None:
        raise TokenError("등록되지 않은 택배사")
    try:
        key.verify(signature, body)          # 한 글자라도 바뀌면 여기서 실패
    except InvalidSignature:
        raise TokenError("서명 불일치 (위조 의심)")
    return payload


CLOCK_SKEW_SECONDS = 60     # 택배사 서버와 로비폰 시계 차이 허용 (이만큼 빈틈도 늘어난다)


def parcel_validity(payload: dict) -> tuple[dt.datetime, dt.datetime]:
    """QR 안의 유효시간 (nbf, exp). 없으면 예전 형식(시간창 QR)이라 거부한다."""
    if not payload.get("nbf") or not payload.get("exp"):
        raise TokenError("유효시간 없는 택배 QR")
    try:
        return dt.datetime.fromisoformat(payload["nbf"]), dt.datetime.fromisoformat(payload["exp"])
    except (TypeError, ValueError):
        raise TokenError("QR 유효시간 형식 오류")


def check_parcel_rules(payload: dict, now: dt.datetime, lobby_dong: str) -> None:
    """동 · 유효시간 확인. 시각은 Pi 시계(오프라인일 땐 RTC) 기준. 날짜는 유효시간에 들어 있다."""
    if payload.get("d") != lobby_dong:
        raise TokenError(f"다른 동({payload.get('d')}동) 택배")
    nbf, exp = parcel_validity(payload)
    skew = dt.timedelta(seconds=CLOCK_SKEW_SECONDS)
    if now < nbf - skew:
        raise TokenError("택배 QR 유효시간 전")
    if now > exp + skew:
        raise TokenError("택배 QR 유효시간 지남")


def parcel_key(payload: dict) -> str:
    """1회 사용 판정에 쓰는 키: 회사 + 운송장번호."""
    return f"{payload.get('c')}:{payload.get('inv')}"
