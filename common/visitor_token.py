"""방문자 QR 토큰: 30초마다 바뀌고, 처음 연 기기에서만 서명할 수 있다.

형식:  "V1." + 초대ID + "." + 시간슬롯 + "." + base64url(기기 서명 64바이트)
- 시간슬롯 = 현재 시각(초) // 30
- 서명 대상 = "초대ID|시간슬롯" (방문자 폰의 WebCrypto ECDSA P-256 개인키로 서명)
- 개인키는 폰 밖으로 나가지 않는다 (extractable: false). 서버는 공개키만 가진다.
"""
import base64
import time


from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from common.tokens import TokenError, b64u_decode
from common import clock

VISITOR_PREFIX = "V1."
SLOT_SECONDS = 30
SLOT_TOLERANCE = 1          # 시계 오차를 고려해 앞뒤 1슬롯(30초)까지 허용


def current_slot(now: float | None = None) -> int:
    return int((clock.time() if now is None else now) // SLOT_SECONDS)


def signed_message(invite_id: str, slot: int) -> bytes:
    return f"{invite_id}|{slot}".encode("ascii")


def parse_visitor_token(token: str):
    """(초대ID, 슬롯, 서명 64바이트)를 돌려준다."""
    if not token.startswith(VISITOR_PREFIX):
        raise TokenError("방문자 QR 형식이 아님")
    parts = token[len(VISITOR_PREFIX):].split(".")
    if len(parts) != 3:
        raise TokenError("QR 내용을 해석할 수 없음")
    invite_id, slot_text, sig_text = parts
    try:
        slot = int(slot_text)
        signature = b64u_decode(sig_text)
    except Exception:
        raise TokenError("QR 내용을 해석할 수 없음")
    if len(signature) != 64:
        raise TokenError("QR 내용을 해석할 수 없음")
    return invite_id, slot, signature


def load_device_key(spki_b64: str):
    key = serialization.load_der_public_key(base64.b64decode(spki_b64))
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise ValueError("P-256 공개키가 아닙니다")
    return key


def verify_device_signature(spki_b64: str, invite_id: str, slot: int, raw_sig: bytes) -> bool:
    """WebCrypto 서명은 r||s(64바이트) 형식이라 DER로 바꿔서 검증한다."""
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    try:
        load_device_key(spki_b64).verify(encode_dss_signature(r, s),
                                         signed_message(invite_id, slot),
                                         ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False
