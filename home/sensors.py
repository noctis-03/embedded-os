"""세대 센서·출력 장치.

VirtualDevices : 부품 없이 (개발 컴퓨터, 부품을 아직 안 붙인 Pi). 값은 테스트 패널이 /api/sensors 로 넣는다.
RemoteDevices  : 세대 도어락 ESP32 (Wi-Fi). ESP32가 /api/io 로 리드 스위치 값을 보내고 도어락·부저 상태를 받아 간다.
                 ESP32가 안 붙어 있으면 VirtualDevices와 똑같다.
HardwareDevices: Pi + 부품. 없는 부품은 건너뛰고 그 값만 가상으로 둔다 (부분 연결 가능).
  - HLK-LD2410C 레이더 (UART) → 현관/거실 구역
  - 리드 스위치 2개 (현관문·중문)
  - 도어락 (서보 또는 릴레이, config.DOORLOCK_KIND), 능동 부저
  - 무게 매트 HX711 (선택)
"""
import logging
import threading
import time

from common.servo import ServoDoor
from home import config
from home.judge import Snapshot

log = logging.getLogger("home.sensors")


class VirtualDevices:
    real = False

    def __init__(self):
        self.snap = Snapshot()
        self.lock = threading.Lock()
        self.locked = True
        self.buzzer = False
        self.parts = {}                       # 부품 이름 → 실제 연결 여부 (가상은 모두 False)

    def read(self) -> Snapshot:
        with self.lock:
            return Snapshot(**vars(self.snap))

    def set(self, **values) -> None:
        """테스트 패널(비상용)에서 센서 값을 바꾼다."""
        kinds = {"door_open": bool, "inner_open": bool, "count": int, "weight_g": float,
                 "x_cm": float, "y_cm": float}
        with self.lock:
            for k, v in values.items():
                if k == "zone":
                    self.snap.zone = v if v in ("none", "entry", "living") else "none"
                    if v == "none":
                        self.snap.count = 0
                    elif self.snap.count == 0:
                        self.snap.count = 1
                elif k in kinds:
                    setattr(self.snap, k, None if v is None else kinds[k](v))

    def open_lock(self) -> None:
        self.locked = False
        threading.Timer(config.RELAY_OPEN_SECONDS, self._relock).start()

    def _relock(self) -> None:
        self.locked = True

    def set_buzzer(self, on: bool) -> None:
        self.buzzer = on

    def close(self) -> None:
        pass


def pressure_level(raw: float) -> float:
    """센서 값 → '눌린 정도' (클수록 세게 눌림). 이 모듈은 누를수록 값이 작아져서 뒤집는다."""
    return 4095 - raw if config.PRESSURE_INVERT else raw


def pressure_to_grams(raw: float, empty_level: float = 0.0) -> float:
    """박막 압력 센서 값 → 대략 g (저울 아님. '놓였나'를 보는 용도).
    empty_level: 빈 매트의 눌린 정도 (자동 영점). 거기서 PRESSURE_ZERO_RAW(흔들림 폭)보다 더 눌려야 무게로 친다."""
    pressed = pressure_level(raw) - empty_level
    return max(0.0, pressed - config.PRESSURE_ZERO_RAW) * config.PRESSURE_G_PER_RAW


def ultrasonic_zone(cm: float) -> str:
    if cm < 0 or cm >= config.ULTRASONIC_EMPTY_CM:
        return "none"
    return "living" if cm < config.ULTRASONIC_LINE_CM else "entry"


def ultrasonic_to_room_cm(cm: float) -> float:
    """모형 거리 → 실제 집 크기로 환산 (화면의 3D 현관은 레이더 기준선 180cm, 현관 끝 400cm로 그린다)."""
    line, empty = config.ULTRASONIC_LINE_CM, config.ULTRASONIC_EMPTY_CM
    if cm < line:
        return max(0.0, cm) / line * config.RADAR_ENTRY_MIN_CM
    return config.RADAR_ENTRY_MIN_CM + (cm - line) / (empty - line) * (400 - config.RADAR_ENTRY_MIN_CM)


class RemoteDevices(VirtualDevices):
    """ESP32 세대 도어락. 최근 ESP32_TIMEOUT_SECONDS 안에 연락이 있으면 실제 부품으로 본다."""
    REMOTE_PARTS = ("door", "inner", "relay", "buzzer")    # ESP32가 맡는 부품 (relay = 화면의 '도어락')

    def __init__(self):
        super().__init__()
        self.last_seen = None
        self.distance_cm = None                  # 초음파가 마지막으로 잰 거리 (모형 cm)
        self._zone_seen, self._zone_runs = None, 0
        self.pressure_empty = None               # 자동 영점: 지금까지 본 가장 덜 눌린 값 = 빈 매트

    @property
    def real(self) -> bool:
        return self.last_seen is not None and time.monotonic() - self.last_seen < config.ESP32_TIMEOUT_SECONDS

    def report(self, door_open: bool, inner_open: bool, distance_cm=None, pressure_raw=None) -> dict:
        """ESP32가 보낸 리드 스위치 값과 초음파 거리. 돌려주는 값으로 ESP32가 부저(·서보)를 움직인다."""
        with self.lock:
            self.snap.door_open = bool(door_open)
            self.snap.inner_open = bool(inner_open)
            if distance_cm is not None:
                self._ultrasonic(float(distance_cm))
            if pressure_raw is not None and float(pressure_raw) >= 0:
                self.snap.weight_g = self._pressure(float(pressure_raw))
        self.last_seen = time.monotonic()
        self.parts.update({part: True for part in self.REMOTE_PARTS})
        if distance_cm is not None:
            self.parts["radar"] = True           # 화면의 '레이더' 칸 = 초음파 (레이더 대체)
        if pressure_raw is not None and float(pressure_raw) >= 0:
            self.parts["weight"] = True          # 화면의 '무게 매트' 칸 = 박막 압력 센서
        return {"locked": self.locked, "buzzer": self.buzzer}

    def _pressure(self, raw: float) -> float:
        """빈 매트 값을 스스로 기억한다 (S-GND 저항을 달면 빈 매트가 4095가 아니고, 저항마다 다르다).
        가장 덜 눌린 값을 영점으로 → 상자가 있어도 영점이 올라가지 않는다."""
        if not config.PRESSURE_AUTO_ZERO:
            return pressure_to_grams(raw)
        level = pressure_level(raw)
        if self.pressure_empty is None or level < self.pressure_empty:
            self.pressure_empty = level
        return pressure_to_grams(raw, self.pressure_empty)

    def _ultrasonic(self, cm: float) -> None:
        """거리 → 구역. 같은 구역이 ULTRASONIC_STEADY번 연달아 나와야 바꾼다 (한 번 튄 값으로 알람이 울리지 않게)."""
        zone = ultrasonic_zone(cm)
        self.distance_cm = cm if cm >= 0 else None
        if zone == self._zone_seen:
            self._zone_runs += 1
        else:
            self._zone_seen, self._zone_runs = zone, 1
        if self._zone_runs >= config.ULTRASONIC_STEADY:
            self.snap.zone = zone
            self.snap.count = 0 if zone == "none" else 1
            self.snap.y_cm = None if zone == "none" else ultrasonic_to_room_cm(cm)

    def read(self) -> Snapshot:
        if not self.real and self.parts:
            self.parts.clear()                               # ESP32가 끊기면 화면에 '(가상)' 표시
        return super().read()


class HardwareDevices(VirtualDevices):
    """있는 부품만 실제 값으로 바꾼다. 나머지는 VirtualDevices처럼 패널 값으로 남는다."""
    real = True

    def __init__(self):
        super().__init__()
        self._radar = None
        self._door = self._inner = self._relay = self._buzzer = None
        self._hx = None
        try:
            from gpiozero import Button, OutputDevice, Buzzer
            self._door = Button(config.DOOR_REED_PIN, pull_up=True)     # 닫힘 = 눌림(LOW)
            self._inner = Button(config.INNER_REED_PIN, pull_up=True)
            self._buzzer = Buzzer(config.BUZZER_PIN)
            self.parts.update(door=True, inner=True, buzzer=True)
        except Exception as error:                                       # gpiozero 없음 · 권한 · 핀 사용 중
            log.warning("GPIO 부품을 쓸 수 없어요: %s", error)
        try:
            if config.DOORLOCK_KIND == "servo":
                self._relay = ServoDoor(config.DOORLOCK_RELAY_PIN, config.SERVO_LOCKED_ANGLE, config.SERVO_OPEN_ANGLE)
            else:
                self._relay = OutputDevice(config.DOORLOCK_RELAY_PIN, active_high=True, initial_value=False)
            self.parts["relay"] = True                                   # 화면에서는 '도어락'
        except Exception as error:
            log.warning("도어락(%s)을 쓸 수 없어요: %s", config.DOORLOCK_KIND, error)
        try:
            import serial
            self._radar = LD2410C(serial.Serial(config.RADAR_PORT, 115200, timeout=0.1))
            self.parts["radar"] = True
        except Exception as error:
            log.warning("레이더(LD2410C)를 열 수 없어요: %s", error)
        try:
            self._hx = HX711(config.HX711_DOUT_PIN, config.HX711_SCK_PIN)
            self.parts["weight"] = True
        except Exception as error:
            log.info("무게 매트(HX711) 없음: %s", error)

    def read(self) -> Snapshot:
        snap = super().read()
        if self._door is not None:
            snap.door_open = not self._door.is_pressed
            snap.inner_open = not self._inner.is_pressed
        if self._radar is not None:
            target = self._radar.latest()
            if target is None or not target["present"]:
                snap.zone, snap.count = "none", 0
            else:
                snap.count = 1
                snap.zone = "entry" if target["distance_cm"] >= config.RADAR_ENTRY_MIN_CM else "living"
                snap.y_cm = target["distance_cm"]
        if self._hx is not None:
            grams = self._hx.grams()
            if grams is not None:
                snap.weight_g = grams
        return snap

    def open_lock(self) -> None:
        super().open_lock()
        if self._relay is not None:
            self._relay.on()
            threading.Timer(config.RELAY_OPEN_SECONDS, self._relay.off).start()

    def set_buzzer(self, on: bool) -> None:
        super().set_buzzer(on)
        if self._buzzer is not None:
            self._buzzer.beep(0.25, 0.25) if on else self._buzzer.off()

    def close(self) -> None:
        for part in (self._door, self._inner, self._relay, self._buzzer):
            try:
                part and part.close()
            except Exception:
                pass


class LD2410C:
    """HLK-LD2410C 기본 보고 프레임 읽기 (UART 115200bps).

    F4 F3 F2 F1 | 길이(2) | 02 AA | 상태(1) 움직임거리(2) 에너지(1) 정지거리(2) 에너지(1) 감지거리(2) | 55 00 | F8 F7 F6 F5
    상태: 0 없음, 1 움직임, 2 정지, 3 둘 다. 거리는 cm, 리틀엔디언.
    """
    HEAD, TAIL = b"\xf4\xf3\xf2\xf1", b"\xf8\xf7\xf6\xf5"

    def __init__(self, port):
        self.port = port
        self.buf = b""
        self._latest = None
        self._at = 0.0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                self.buf += self.port.read(64)
            except Exception:
                time.sleep(0.5)
                continue
            while True:
                start = self.buf.find(self.HEAD)
                if start < 0:
                    self.buf = self.buf[-3:]
                    break
                end = self.buf.find(self.TAIL, start)
                if end < 0:
                    self.buf = self.buf[start:]
                    break
                frame = self.buf[start:end + 4]
                self.buf = self.buf[end + 4:]
                parsed = self.parse(frame)
                if parsed:
                    self._latest, self._at = parsed, time.monotonic()

    @classmethod
    def parse(cls, frame: bytes) -> dict | None:
        if len(frame) < 23 or not frame.startswith(cls.HEAD) or frame[6] not in (0x01, 0x02) or frame[7] != 0xAA:
            return None
        state = frame[8]
        moving = int.from_bytes(frame[9:11], "little")
        still = int.from_bytes(frame[12:14], "little")
        distance = moving if state in (1, 3) else still
        return {"present": state != 0, "state": state, "distance_cm": distance}

    def latest(self) -> dict | None:
        if self._latest is None or time.monotonic() - self._at > 1.0:     # 1초 넘게 소식 없으면 모름
            return None
        return self._latest


class HX711:
    """HX711 로드셀 앰프 비트뱅 읽기 (gpiozero). 켤 때 무게를 0으로 맞춘다."""

    def __init__(self, dout, sck):
        from gpiozero import DigitalInputDevice, DigitalOutputDevice
        self.dout = DigitalInputDevice(dout)
        self.sck = DigitalOutputDevice(sck)
        self.offset = 0
        samples = [v for v in (self._raw() for _ in range(5)) if v is not None]
        if not samples:
            raise RuntimeError("HX711 응답 없음")
        self.offset = sum(samples) / len(samples)

    def _raw(self) -> int | None:
        deadline = time.monotonic() + 0.5
        while self.dout.value:                       # 준비되면 LOW
            if time.monotonic() > deadline:
                return None
            time.sleep(0.001)
        value = 0
        for _ in range(24):
            self.sck.on(); self.sck.off()
            value = (value << 1) | int(self.dout.value)
        self.sck.on(); self.sck.off()                # 게인 128
        if value & 0x800000:
            value -= 1 << 24
        return value

    def grams(self) -> float | None:
        raw = self._raw()
        return None if raw is None else max(0.0, (raw - self.offset) * config.HX711_GRAMS_PER_UNIT)
