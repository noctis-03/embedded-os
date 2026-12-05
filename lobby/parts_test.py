"""공동현관 부품 하나씩 확인 (배선 점검용). Pi에서만.

    python3 -m lobby.parts_test            # 전부 차례로
    python3 -m lobby.parts_test relay      # 릴레이만 (relay · green · yellow · red · servo · motor · buzzer · oled)
    python3 -m lobby.parts_test motor      # 문 모터 맞추기 (세기·시간을 바꿔 가며)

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
    "motor": ("문 모터 (열기 → 닫기)", getattr(config, "PIN_DOOR_MOTOR_A", 12)),
    "oled": ("OLED 화면", getattr(config, "OLED_I2C_ADDRESS", 0x3C)),
    "buzzer": ("스피커" if getattr(config, "SOUND", "buzzer") == "speaker" else "부저", config.PIN_BUZZER),
}


def motor_tune() -> None:
    """문 모터 맞추기: 열기·닫기를 돌려 보고 세기·시간을 바꿔 가며 맞춘다. 맞춘 값은 lobby/config.py에 적는다."""
    from common.motor_door import MotorDoor
    speed, open_s, close_s = config.MOTOR_SPEED, config.MOTOR_OPEN_SECONDS, config.MOTOR_CLOSE_SECONDS
    reverse = config.MOTOR_REVERSE
    hz = getattr(config, "MOTOR_PWM_HZ", 100)
    print(f"[문 모터] IN+ GPIO{config.PIN_DOOR_MOTOR_A} · IN- GPIO{config.PIN_DOOR_MOTOR_B}")
    print("  o 열기 · c 닫기 · s 0.5 세기 · t 0.3 여는 시간 · u 0.3 닫는 시간 · f 1000 깜빡임(Hz) · r 방향 바꾸기 · q 끝")
    print("  세기 1.0 미만에서 '삐~' 소리가 나면: s 1 + 시간 줄이기, 또는 f 1000")
    door = MotorDoor(config.PIN_DOOR_MOTOR_A, config.PIN_DOOR_MOTOR_B, speed, open_s, close_s,
                     config.MOTOR_KICK_SECONDS, reverse, close_at_start=False, pwm_hz=hz)
    while True:
        print(f"  지금: 세기 {speed} · 열기 {open_s}초 · 닫기 {close_s}초 · 깜빡임 {hz:g}Hz · 방향 바꿈 {reverse}")
        cmd = input("  > ").strip().split()
        if not cmd:
            continue
        if cmd[0] == "q":
            break
        try:
            if cmd[0] == "o":
                door.on()
            elif cmd[0] == "c":
                door.off()
            elif cmd[0] == "s":
                speed = door.speed = float(cmd[1])
            elif cmd[0] == "t":
                open_s = door.open_seconds = float(cmd[1])
            elif cmd[0] == "u":
                close_s = door.close_seconds = float(cmd[1])
            elif cmd[0] == "f":
                hz = float(cmd[1])
                door.set_pwm_hz(hz)
            elif cmd[0] == "r":
                reverse = not reverse
                door.close()
                door = MotorDoor(config.PIN_DOOR_MOTOR_A, config.PIN_DOOR_MOTOR_B, speed, open_s, close_s,
                                 config.MOTOR_KICK_SECONDS, reverse, close_at_start=False, pwm_hz=hz)
        except (IndexError, ValueError):
            print("  숫자를 같이 적어 주세요 (예: s 0.5)")
        time.sleep(0.1)
    door.close()
    print("  lobby/config.py에 적을 값:")
    print(f"    MOTOR_SPEED = {speed}\n    MOTOR_OPEN_SECONDS = {open_s}\n    MOTOR_CLOSE_SECONDS = {close_s}\n"
          f"    MOTOR_REVERSE = {reverse}\n    MOTOR_PWM_HZ = {hz:g}")
    print("  ❌ 안 돌면: 선(G·V·IN+·IN-), 세기 올리기(s 0.7), 출발 세게(MOTOR_KICK_SECONDS)")


def oled_test() -> None:
    from common.oled import Oled
    address = config.OLED_I2C_ADDRESS
    print(f"[OLED] I²C 버스 {config.OLED_I2C_BUS} · 주소 0x{address:02X} (SDA GPIO2(3) · SCL GPIO3(5))")
    try:
        oled = Oled(config.OLED_I2C_BUS, address, getattr(config, "OLED_COLUMN_OFFSET", 0))
    except Exception as error:
        print(f"  ❌ 연결 안 됨: {error}")
        print("  확인할 것: sudo raspi-config nonint do_i2c 0 → 재부팅, i2cdetect -y 1 에 3c/3d가 보이나, SDA·SCL 바뀜, VCC·GND")
        return
    oled.show("101동 공동현관", "QR을 비춰 주세요")
    answer = input("  화면에 '101동 공동현관'이 보이나요? (y/n) ").strip().lower()
    if answer.startswith("y"):
        oled.show("출입 허용", "CJ대한통운 · 101동 1203호 택배")
        input("  긴 글이 두 줄로 나뉘어 보이면 Enter ")
        print("  ✅ 정상 (글자가 2칸 밀려 보이면 OLED_COLUMN_OFFSET = 2)")
    else:
        print("  ❌ 확인할 것: 주소(0x3C/0x3D), 한글이 □면 sudo apt install fonts-noto-cjk")
    oled.close()


def main() -> None:
    from lobby.hardware import door_kind
    kind = door_kind(config)
    names = sys.argv[1:] or [n for n in PARTS
                             if (n != "relay" or getattr(config, "USE_RELAY", True))
                             and (n not in ("servo", "motor") or n == kind)
                             and (n != "oled" or getattr(config, "USE_OLED", False))]
    unknown = [n for n in names if n not in PARTS]
    if unknown:
        sys.exit(f"모르는 부품: {', '.join(unknown)} (가능: {', '.join(PARTS)})")
    try:
        from gpiozero import OutputDevice
    except ImportError:
        sys.exit("gpiozero가 없어요. Pi에서 실행하세요.")
    for name in names:
        label, pin = PARTS[name]
        if name == "motor":
            motor_tune()
            continue
        if name == "oled":
            oled_test()
            continue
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
