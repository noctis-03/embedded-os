"""다른 기기(발표자 iPad) 카메라 영상으로 QR 읽기.

iPad 발표 화면이 카메라 프레임(JPEG)을 단지 서버로 보내면, 단지 서버가 101동 로비폰이나
세대 모듈(도어락)의 /api/frame 으로 넘긴다. 받는 쪽은 FrameInbox에 넣고, 자기 카메라처럼
프레임을 꺼내 QR을 읽는다. Pi 카메라를 고치기 전까지 쓰는 대체 카메라다.
"""
import threading
import time

FRAME_MAX_BYTES = 600_000      # 640×480 JPEG면 보통 30~80KB
LIVE_SECONDS = 3.0             # 이 시간 안에 프레임이 왔으면 'iPad 카메라 연결됨'


class FrameInbox:
    """가장 최근 프레임 하나만 보관한다 (밀린 프레임은 버림 → 늘 지금 화면을 읽는다)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._jpeg = None
        self._seq = 0
        self.last_at = 0.0

    def put(self, jpeg: bytes) -> None:
        with self._cond:
            self._jpeg = jpeg
            self._seq += 1
            self.last_at = time.monotonic()
            self._cond.notify_all()

    def live(self) -> bool:
        return time.monotonic() - self.last_at < LIVE_SECONDS

    def frames(self, stop: threading.Event | None = None):
        """새 프레임이 올 때마다 BGR 이미지를 내보낸다 (끝없이)."""
        import cv2
        import numpy as np
        seen = 0
        while not (stop and stop.is_set()):
            with self._cond:
                self._cond.wait_for(lambda: self._seq != seen, timeout=1.0)
                if self._seq == seen:
                    continue
                seen, jpeg = self._seq, self._jpeg
            frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            if frame is not None:
                yield frame


def make_decoder():
    """frame → [QR 문자열]. Pi처럼 pyzbar가 있으면 그걸 쓰고, 없으면 OpenCV 내장 QR 인식기."""
    import cv2
    try:
        from pyzbar.pyzbar import ZBarSymbol, decode

        def by_zbar(frame):
            gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            return [r.data.decode("utf-8", errors="replace") for r in decode(gray, symbols=[ZBarSymbol.QRCODE])]
        return by_zbar
    except ImportError:                       # zbar 라이브러리가 없는 개발 컴퓨터
        detector = cv2.QRCodeDetector()

        def by_opencv(frame):
            text, _, _ = detector.detectAndDecode(frame)
            return [text] if text else []
        return by_opencv


def iter_remote_codes(inbox: FrameInbox, on_frame=None, stop: threading.Event | None = None):
    """(QR 문자열, 인식에 걸린 초)를 끝없이 내보낸다. lobby.scanner.iter_qr_codes와 같은 모양."""
    decode = make_decoder()
    for frame in inbox.frames(stop):
        started = time.monotonic()
        if on_frame:
            on_frame(frame)
        for text in decode(frame):
            yield text, time.monotonic() - started


def dedupe(codes, ignore_seconds: float):
    """같은 QR은 한 번만 내보낸다. 카메라 앞에 계속 있는 동안은 무시하고,
    ignore_seconds 넘게 안 보였다가 다시 보이면 그때 다시 내보낸다.
    (문이 열린 뒤에도 QR을 들고 있으면 '이미 사용됨'으로 다시 거부되던 것을 막는다)"""
    last_seen = {}
    for text, seconds in codes:
        now = time.monotonic()
        fresh = now - last_seen.get(text, -1e9) >= ignore_seconds
        last_seen[text] = now                       # 보일 때마다 갱신 → 들고 있는 동안은 계속 무시
        if fresh:
            yield text, seconds
