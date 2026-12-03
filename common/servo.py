"""서보로 여닫는 모형 문 (공동현관 문, 세대 도어락 공용).

on() = 열림 각도, off() = 닫힘 각도. 릴레이(gpiozero OutputDevice)와 같은 모양으로 쓴다.
움직인 뒤 신호를 끊어(detach) 소프트웨어 PWM 떨림과 전류를 줄인다.
서보 전원(5V)은 따로 주고 GND만 Pi와 묶는다.
"""
import threading


class ServoDoor:
    SETTLE_SECONDS = 0.6

    def __init__(self, pin: int, closed_angle: float, open_angle: float):
        from gpiozero import AngularServo
        self.closed_angle, self.open_angle = closed_angle, open_angle
        self._servo = AngularServo(pin, min_angle=0, max_angle=180,
                                   min_pulse_width=0.0005, max_pulse_width=0.0025)
        self._timer = None
        self.off()

    def _move(self, angle: float) -> None:
        if self._timer:
            self._timer.cancel()
        self._servo.angle = angle
        self._timer = threading.Timer(self.SETTLE_SECONDS, self._servo.detach)
        self._timer.daemon = True
        self._timer.start()

    def on(self) -> None:
        self._move(self.open_angle)

    def off(self) -> None:
        self._move(self.closed_angle)

    def close(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._servo.close()
