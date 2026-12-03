"""로비폰 화면 상태. 판정 스레드가 바꾸고, 웹 화면이 변경을 실시간으로 받는다."""
import threading
import time


class UIState:
    def __init__(self, lobby_name: str):
        self._cond = threading.Condition()
        self.version = 0
        self.data = {
            "lobby": lobby_name,
            "status": "idle",        # idle / checking / allowed / denied
            "online": False,         # 단지 서버 연결 여부
            "blocked": False,        # 시연용 네트워크 차단 스위치
            "camera": False,         # 카메라 미리보기 있음
            "presence": None,        # 접근 감지: True 사람 있음 / False 없음(화면 어둡게) / None PIR 없음
            "presence_motion": False,  # PIR이 지금 감지 중
            "presence_until": 0.0,   # 화면이 어두워질 시각 (clock.time 기준). 감지 중이면 0
            "presence_hold": 0.0,    # 마지막 감지 뒤 화면을 켜 두는 시간 (초)
            "presence_paused": False,  # 자동 꺼짐 멈춤 (화면 버튼): True면 사람이 없어도 화면을 켜 둔다
            "camera_src": "",        # "pi" (Pi 카메라) / "ipad" (발표자 iPad 카메라) / "" (없음)
            "kind": "", "title": "", "explain": "", "label": "", "reason": "",
            "until": 0.0, "duration": 0.0,
            "steps": [],             # 판정 단계 [{name, state(ok/no/pause/skip), detail}] (확인 중·결과 화면 체크리스트)
            "step_seconds": 0.35,    # 확인 중 화면에서 단계를 하나씩 채우는 간격
        }
        self.jpeg = None             # 최신 카메라 프레임 (JPEG)
        self._last_frame = 0.0

    def update(self, **changes) -> None:
        with self._cond:
            if all(self.data.get(k) == v for k, v in changes.items()):
                return
            self.data.update(changes)
            self.version += 1
            self._cond.notify_all()

    def snapshot(self):
        with self._cond:
            return self.version, dict(self.data)

    def wait_change(self, version: int, timeout: float = 15.0):
        with self._cond:
            self._cond.wait_for(lambda: self.version != version, timeout)
            return self.version, dict(self.data)

    def set_frame(self, frame, fps: float = 8.0) -> None:
        """카메라 프레임을 미리보기용 JPEG로 저장 (초당 fps장까지만)."""
        now = time.monotonic()
        if now - self._last_frame < 1.0 / fps:
            return
        self._last_frame = now
        import cv2
        h, w = frame.shape[:2]                       # Pi 카메라 16:9, iPad 4:3 → 비율을 지켜 줄인다
        small = cv2.resize(frame, (480, max(1, round(480 * h / w))))
        ok, buffer = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            self.jpeg = buffer.tobytes()
