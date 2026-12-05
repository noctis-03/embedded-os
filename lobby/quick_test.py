"""부품 하나를 묻지 않고 바로 움직여 본다 (메뉴 버튼용). parts_test와 달리 Enter·y/n을 치지 않는다.

    python3 -m lobby.quick_test lights|sound|door|door_close|oled|pir|button

시연이 켜져 있으면 핀을 이미 쓰고 있어서 실패한다 → 먼저 시연을 끈다.
"""
import sys
import time

from lobby import config


def lights():
    from gpiozero import LED
    for name, pin in (("초록", config.PIN_LED_GREEN), ("노랑", config.PIN_LED_YELLOW), ("빨강", config.PIN_LED_RED)):
        led = LED(pin)
        print(f"신호등 {name} (GPIO{pin})", flush=True)
        led.on()
        time.sleep(0.7)
        led.off()
        led.close()


def sound():
    from lobby.hardware import ALLOW_TONE, REJECT_TONE, Sound
    s = Sound(config)
    print("허용음", flush=True)
    s.play(ALLOW_TONE)
    time.sleep(0.5)
    print("거부음", flush=True)
    s.play(REJECT_TONE)
    s.dev.close()


def _door():
    from lobby.hardware import door_kind
    kind = door_kind(config)
    if kind == "motor":
        from common.motor_door import from_config
        return kind, from_config(config, close_at_start=False)
    if kind == "servo":
        from common.servo import ServoDoor
        return kind, ServoDoor(config.PIN_DOOR_SERVO, config.DOOR_SERVO_CLOSED_ANGLE, config.DOOR_SERVO_OPEN_ANGLE)
    raise SystemExit("문이 설정돼 있지 않아요 (DOOR_KIND)")


def _wait(kind, seconds):
    time.sleep((seconds if kind == "motor" else 0.6) + 0.3)


def door():
    kind, d = _door()
    print("문 열기", flush=True)
    d.on()
    _wait(kind, getattr(config, "MOTOR_OPEN_SECONDS", 0))
    time.sleep(1.0)
    print("문 닫기", flush=True)
    d.off()
    _wait(kind, getattr(config, "MOTOR_CLOSE_SECONDS", 0))
    d.close()


def door_close():
    kind, d = _door()
    print("문 닫기 (위치 맞추기)", flush=True)
    d.off()
    _wait(kind, getattr(config, "MOTOR_CLOSE_SECONDS", 0))
    d.close()


def oled():
    from common.oled import Oled
    o = Oled(config.OLED_I2C_BUS, config.OLED_I2C_ADDRESS, getattr(config, "OLED_COLUMN_OFFSET", 0))
    print("OLED: 출입 허용 문구 → 3초 뒤 기다림 문구", flush=True)
    o.show("출입 허용", "CJ대한통운 · 101동 1203호 택배")
    time.sleep(3)
    o.show(f"{config.LOBBY_DONG}동 공동현관", "QR을 비춰 주세요")


def pir():
    from gpiozero import MotionSensor
    sensor = MotionSensor(config.PIN_PIR)
    print("10초 동안 PIR 감지를 봐요. 손을 흔들어 보세요", flush=True)
    last = None
    end = time.monotonic() + 10
    while time.monotonic() < end:
        now = bool(sensor.motion_detected)
        if now != last:
            print("  감지됨 ●" if now else "  없음 ○", flush=True)
            last = now
        time.sleep(0.1)
    sensor.close()


def button():
    from lobby.hardware import make_stop_button
    b, kind = make_stop_button(config)
    print(f"시연 끄기 버튼 GPIO{config.PIN_STOP_BUTTON} ({kind}). 10초 동안 눌러 보세요", flush=True)
    last = None
    end = time.monotonic() + 10
    while time.monotonic() < end:
        now = b.is_pressed
        if now != last:
            print("  누름 ●" if now else "  뗌 ○", flush=True)
            last = now
        time.sleep(0.05)
    b.close()
    print("누를 때 '누름'이 안 나오면: V·G·S 선, 그리고 버튼을 누르지 않은 채로 다시 시험", flush=True)


ACTIONS = {"lights": lights, "sound": sound, "door": door, "door_close": door_close, "oled": oled, "pir": pir, "button": button}


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in ACTIONS:
        sys.exit(f"가능: {', '.join(ACTIONS)}")
    try:
        ACTIONS[name]()
        print("끝", flush=True)
    except ImportError as error:
        sys.exit(f"필요한 것이 없어요 (Pi에서 실행하세요): {error}")
    except Exception as error:
        busy = "busy" in str(error).lower() or "in use" in str(error).lower()
        if not busy:
            sys.exit(f"실패: {error}")
        print(f"핀을 이미 쓰고 있어요 ({error})", flush=True)
        running = demo_processes()
        if running:
            print("켜져 있는 시연 프로그램:", flush=True)
            for line in running:
                print("  " + line, flush=True)
            sys.exit("→ 메뉴의 '■ 시연 끄기'를 누르고 다시 눌러 주세요")
        sys.exit("→ 시연은 꺼져 있어요. 다른 터미널에서 parts_test 등을 켜 두었으면 끄고, 그래도 안 되면 '다시 시작'")


def demo_processes() -> list:
    import subprocess
    result = subprocess.run(["pgrep", "-af", "[r]un.py|[-]m (lobby[.]main|home[.]main|lobby[.]parts_test)"],
                            capture_output=True, text=True)
    return [line for line in result.stdout.splitlines() if line.strip()]


if __name__ == "__main__":
    main()
