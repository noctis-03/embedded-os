"""문(릴레이)·신호등·부저·안내 문구.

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
        self.volume = min(0.5, max(0.02, float(getattr(cfg, "SPEAKER_VOLUME", 0.5))))
        self._lock = threading.Lock()

    def play(self, tones) -> None:
        with self._lock:
            for hz, seconds in tones:
                if hz <= 0:
                    self.dev.off()
                elif self.kind == "speaker":
                    self.dev.frequency = hz
                    self.dev.value = self.volume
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


class Hardware:
    def __init__(self, cfg):
        self.mock = not cfg.USE_GPIO
        if not self.mock:
            try:
                from gpiozero import LED, OutputDevice
                self.relay = OutputDevice(cfg.PIN_RELAY, active_high=cfg.RELAY_ACTIVE_HIGH,
                                          initial_value=False)
                self.green = LED(cfg.PIN_LED_GREEN)
                self.yellow = LED(cfg.PIN_LED_YELLOW)
                self.red = LED(cfg.PIN_LED_RED)
                self.sound = Sound(cfg)
            except Exception as error:
                print(f"[하드웨어] GPIO를 쓸 수 없어 화면 출력 모드로 실행합니다: {error}")
                self.mock = True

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
        self.relay.on()
        time.sleep(seconds)
        self.relay.off()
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
