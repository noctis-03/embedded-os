"""공동현관 부품 하나씩 확인 (배선 점검용). Pi에서만.

    python3 -m lobby.parts_test            # 전부 차례로
    python3 -m lobby.parts_test relay      # 릴레이만 (relay · green · yellow · red · buzzer)

각 부품을 1초 켰다 끈다. 핀은 lobby/config.py 그대로 쓴다.
"""
import sys
import time

from lobby import config

PARTS = {
    "relay": ("릴레이 (딸깍 + 모듈 LED)", config.PIN_RELAY),
    "green": ("신호등 초록", config.PIN_LED_GREEN),
    "yellow": ("신호등 노랑", config.PIN_LED_YELLOW),
    "red": ("신호등 빨강", config.PIN_LED_RED),
    "servo": ("문 서보 (열림 → 닫힘)", config.PIN_DOOR_SERVO),
    "buzzer": ("스피커" if getattr(config, "SOUND", "buzzer") == "speaker" else "부저", config.PIN_BUZZER),
}


def main() -> None:
    names = sys.argv[1:] or [n for n in PARTS if n != "relay" or getattr(config, "USE_RELAY", True)]
    unknown = [n for n in names if n not in PARTS]
    if unknown:
        sys.exit(f"모르는 부품: {', '.join(unknown)} (가능: {', '.join(PARTS)})")
    try:
        from gpiozero import OutputDevice
    except ImportError:
        sys.exit("gpiozero가 없어요. Pi에서 실행하세요.")
    for name in names:
        label, pin = PARTS[name]
        if name == "servo":
            from common.servo import ServoDoor
            servo = ServoDoor(pin, config.DOOR_SERVO_CLOSED_ANGLE, config.DOOR_SERVO_OPEN_ANGLE)
            input(f"[{label}] GPIO{pin} · Enter를 누르면 {config.DOOR_SERVO_OPEN_ANGLE}°로 열고 2초 뒤 {config.DOOR_SERVO_CLOSED_ANGLE}°로 닫습니다 ")
            servo.on()
            time.sleep(2)
            servo.off()
            time.sleep(0.8)
            answer = input("  움직였나요? (y/n) ").strip().lower()
            print("  ✅ 정상" if answer.startswith("y") else f"  ❌ 확인할 것: 신호선 GPIO{pin}, 서보 5V 전원, GND 공통")
            servo.close()
            continue
        if name == "buzzer":
            from lobby.hardware import ALLOW_TONE, REJECT_TONE, Sound
            sound = Sound(config)
            input(f"[{label}] GPIO{pin} · Enter를 누르면 허용음 → 거부음 ")
            sound.play(ALLOW_TONE)
            time.sleep(0.5)
            sound.play(REJECT_TONE)
            answer = input("  두 소리가 들렸나요? (y/n) ").strip().lower()
            print("  ✅ 정상" if answer.startswith("y") else f"  ❌ 확인할 것: GPIO{pin} 선, V·G, 모듈 음량 다이얼")
            sound.dev.close()
            continue
        active_high = config.RELAY_ACTIVE_HIGH if name == "relay" else True
        dev = OutputDevice(pin, active_high=active_high, initial_value=False)
        input(f"[{label}] GPIO{pin} · Enter를 누르면 1초 켭니다 ")
        dev.on()
        time.sleep(1)
        dev.off()
        answer = input("  동작했나요? (y/n) ").strip().lower()
        print("  ✅ 정상" if answer.startswith("y") else f"  ❌ 확인할 것: GPIO{pin} 선, VCC·GND, 모듈 방향")
        dev.close()
    print("끝.")


if __name__ == "__main__":
    main()
