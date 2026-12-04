"""문(릴레이·서보)·신호등·소리·접근 감지(PIR)·안내 문구.

GPIO를 못 쓰는 환경(부품 연결 전, 다른 컴퓨터)에서는 자동으로 화면 출력 모드가 된다.
OLED 안내 문구는 다음 단계에서 show()에 붙인다.
"""
import threading
import time

# 스피커 모듈 음 (진동수 Hz, 길이 초). 0 Hz = 쉼.
ALLOW_TONE = [(1319, 0.12), (1760, 0.22)]            # 띠-리링 (미 → 라, 높은음)
REJECT_TONE = [(440, 0.22), (0, 0.08), (440, 0.22)]   # 삐-삐 (낮은 라 두 번)


class Sound:
    """로비 소리. 스피커 모듈은 PWM으로 음을 만들고, 능동 부저는 켰다 끈다."""

    def __init__(self, cfg):
        self.kind = getattr(cfg, "SOUND", "buzzer")
        if self.kind == "speaker":
            from gpiozero import PWMOutputDevice
            self.dev = PWMOutputDevice(cfg.PIN_BUZZER, frequency=440, initial_value=0)
        else:
            from gpiozero import Buzzer
            self.dev = Buzzer(cfg.PIN_BUZZER)
        self._lock = threading.Lock()

    def play(self, tones) -> None:
        with self._lock:
            for hz, seconds in tones:
                if hz <= 0:
                    self.dev.off()
                elif self.kind == "speaker":
                    self.dev.frequency = hz
                    self.dev.value = 0.5
                else:
                    self.dev.on()
                time.sleep(seconds)
            self.dev.off()

    def allow(self) -> None:
        """허용음 (스피커만. 능동 부저는 허용 때 울리지 않는다). 문 열림 시간을 늦추지 않게 따로 재생."""
        if self.kind == "speaker":
            threading.Thread(target=self.play, args=(ALLOW_TONE,), daemon=True).start()

    def reject(self) -> None:
        if self.kind == "speaker":
            self.play(REJECT_TONE)
        else:
            self.play([(1, 0.15), (0, 0.1), (1, 0.15), (0, 0.1)])


class PresenceHold:
    """PIR 감지를 '사람 있음'으로 바꾼다. 마지막 감지 뒤 hold초 동안은 계속 있음 (PIR이 잠깐 꺼져도 화면이 깜빡이지 않게)."""

    def __init__(self, hold_seconds: float):
        self.hold = hold_seconds
        self.last_seen = None

    def update(self, motion: bool, now: float) -> bool:
        if motion:
            self.last_seen = now
        return self.last_seen is not None and now - self.last_seen < self.hold


def door_kind(cfg) -> str:
    """문을 무엇이 여나: motor · servo · none. (DOOR_KIND가 없던 예전 설정은 USE_DOOR_SERVO로)"""
    kind = getattr(cfg, "DOOR_KIND", None)
    if kind is None:
        kind = "servo" if getattr(cfg, "USE_DOOR_SERVO", False) else "none"
    return kind


class Hardware:
    def __init__(self, cfg):
        self.mock = not cfg.USE_GPIO
        self.pir = None
        self.door_servo = None
        if not self.mock:
            try:
                from gpiozero import LED, OutputDevice
                self.relay = None if not getattr(cfg, "USE_RELAY", True) else OutputDevice(
                                          cfg.PIN_RELAY, active_high=cfg.RELAY_ACTIVE_HIGH,
                                          initial_value=False)
                self.green = LED(cfg.PIN_LED_GREEN)
                self.yellow = LED(cfg.PIN_LED_YELLOW)
                self.red = LED(cfg.PIN_LED_RED)
                self.sound = Sound(cfg)
            except Exception as error:
                print(f"[하드웨어] GPIO를 쓸 수 없어 화면 출력 모드로 실행합니다: {error}")
                self.mock = True
        kind = door_kind(cfg)
        if not self.mock and kind == "servo":
            try:
                from common.servo import ServoDoor
                self.door_servo = ServoDoor(cfg.PIN_DOOR_SERVO, cfg.DOOR_SERVO_CLOSED_ANGLE, cfg.DOOR_SERVO_OPEN_ANGLE)
                print(f"[하드웨어] 공동현관 문 서보 GPIO{cfg.PIN_DOOR_SERVO}")
            except Exception as error:
                print(f"[하드웨어] 문 서보를 쓸 수 없어요: {error}")
        if not self.mock and kind == "motor":
            try:
                from common.motor_door import from_config
                self.door_servo = from_config(cfg)          # 서보와 같은 on()/off()
                print(f"[하드웨어] 공동현관 문 모터 IN+ GPIO{cfg.PIN_DOOR_MOTOR_A} · IN- GPIO{cfg.PIN_DOOR_MOTOR_B}")
            except Exception as error:
                print(f"[하드웨어] 문 모터를 쓸 수 없어요: {error}")
        if not self.mock and getattr(cfg, "USE_PIR", False):
            try:
                from gpiozero import MotionSensor
                self.pir = MotionSensor(cfg.PIN_PIR)
                print(f"[하드웨어] 접근 감지 PIR GPIO{cfg.PIN_PIR} (켠 뒤 1분쯤은 안정화 중)")
            except Exception as error:
                print(f"[하드웨어] PIR을 쓸 수 없어요 (화면은 늘 켜 둠): {error}")

    def motion(self):
        """PIR 감지 여부. PIR이 없으면 None."""
        if self.pir is None:
            return None
        return bool(self.pir.motion_detected)

    def show(self, line1: str, line2: str = "") -> None:
        print(f"[안내] {line1}" + (f" / {line2}" if line2 else ""))

    def processing(self) -> None:
        if not self.mock:
            self.yellow.on()

    def allow(self, seconds: float) -> None:
        if self.mock:
            print(f"[문] 열림 ({seconds}초)")
            time.sleep(seconds)
            print("[문] 닫힘")
            return
        self.yellow.off()
        self.green.on()
        self.sound.allow()
        if self.relay:
            self.relay.on()
        if self.door_servo:
            self.door_servo.on()
        time.sleep(seconds)
        if self.relay:
            self.relay.off()
        if self.door_servo:
            self.door_servo.off()
        self.green.off()

    def reject(self) -> None:
        if self.mock:
            print("[경고] 거부음")
            time.sleep(1)
            return
        self.yellow.off()
        self.red.on()
        self.sound.reject()
        time.sleep(1.0)
        self.red.off()
