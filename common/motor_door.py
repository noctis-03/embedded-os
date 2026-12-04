"""DC 모터(130 모터 + 드라이버 모듈)로 여닫는 모형 문. ServoDoor와 같은 모양: on() 열기, off() 닫기.

서보와 달리 각도를 정할 수 없어서 '정해진 시간만큼 돌리고 멈춘다'. 그래서 문이 열림·닫힘 위치에서
**멈춤턱**에 닿게 만들고, 모터는 약하게 살짝 길게 밀어 턱에 닿게 한다 (기어 비율이 빨라도 위치가 일정해진다).

    IN+ 켜기 = 한쪽 방향, IN- 켜기 = 반대 방향, 둘 다 끄기 = 멈춤.
    출발: kick_seconds 동안 세게(100%) → seconds 동안 speed(0~1)로 → 멈춤.
"""
import threading
import time


class MotorDoor:
    def __init__(self, pin_a: int, pin_b: int, speed: float = 0.4, open_seconds: float = 0.2,
                 close_seconds: float = 0.2, kick_seconds: float = 0.03, reverse: bool = False,
                 close_at_start: bool = True):
        from gpiozero import Motor
        forward, backward = (pin_b, pin_a) if reverse else (pin_a, pin_b)
        self._motor = Motor(forward=forward, backward=backward, pwm=True)
        self.speed, self.kick_seconds = speed, kick_seconds
        self.open_seconds, self.close_seconds = open_seconds, close_seconds
        self._lock = threading.Lock()
        self._run_id = 0
        if close_at_start:            # 켤 때 한 번 닫힘 턱까지 밀어 위치를 맞춘다
            self.off()

    def _drive(self, direction: int, seconds: float) -> None:
        """direction +1 열기 / -1 닫기. 앞의 움직임이 남아 있으면 끊고 새로 시작한다."""
        with self._lock:
            self._run_id += 1
            run_id = self._run_id

        def run():
            move = self._motor.forward if direction > 0 else self._motor.backward
            steps = [(1.0, self.kick_seconds), (self.speed, seconds)]
            for power, length in steps:
                if run_id != self._run_id:
                    return
                if length > 0:
                    move(max(0.0, min(1.0, power)))
                    time.sleep(length)
            if run_id == self._run_id:
                self._motor.stop()

        threading.Thread(target=run, daemon=True).start()

    def on(self) -> None:
        self._drive(+1, self.open_seconds)

    def off(self) -> None:
        self._drive(-1, self.close_seconds)

    def close(self) -> None:
        with self._lock:
            self._run_id += 1
        self._motor.stop()
        self._motor.close()


def from_config(cfg, close_at_start: bool = True) -> MotorDoor:
    return MotorDoor(cfg.PIN_DOOR_MOTOR_A, cfg.PIN_DOOR_MOTOR_B, speed=cfg.MOTOR_SPEED,
                     open_seconds=cfg.MOTOR_OPEN_SECONDS, close_seconds=cfg.MOTOR_CLOSE_SECONDS,
                     kick_seconds=cfg.MOTOR_KICK_SECONDS, reverse=cfg.MOTOR_REVERSE,
                     close_at_start=close_at_start)
