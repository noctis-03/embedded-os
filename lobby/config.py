"""로비폰 설정. 배선이나 모형이 바뀌면 여기만 고친다."""
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 이 로비폰이 설치된 동
LOBBY_DONG = "101"

# 카메라: "picamera2" (CSI 카메라 모듈) 또는 "usb" (USB 웹캠)
CAMERA = "picamera2"
USB_CAMERA_INDEX = 0

# GPIO (BCM 번호). 보고서 2.1 핀 할당표와 같게 유지.
# False면 부품 없이 화면 출력만 한다 (부품 연결 전 테스트용).
USE_GPIO = True
# 릴레이는 빼기로 함 (2026-12-03): 키트에 전기 잠금장치가 없어 문은 서보가 연다.
# 실제 구조에서는 이 자리에 릴레이 + 전기 잠금장치. 다시 달면 True.
USE_RELAY = False
PIN_RELAY = 27
RELAY_ACTIVE_HIGH = True     # 릴레이가 반대로 동작하면 False
# 모형 공동현관 문: "motor"(130 모터 + 드라이버, 2026-12-04~) · "servo"(9G 서보) · "none"
DOOR_KIND = "motor"
# 130 모터 모듈(Keyestudio KS0347): G → GND(6) · V → 5V(2) · IN+ → GPIO12(32) · IN- → GPIO13(33)
# 각도를 못 정해서 '정해진 시간만큼' 돌린다. 문이 열림·닫힘 위치에서 멈춤턱에 닿게 만들고 아래 값을 맞춘다:
#   python3 -m lobby.parts_test motor
PIN_DOOR_MOTOR_A = 12        # IN+
PIN_DOOR_MOTOR_B = 13        # IN-
MOTOR_SPEED = 1.0            # 미는 세기 0~1 (너무 빠르면 낮추고, 안 움직이면 높인다)
MOTOR_OPEN_SECONDS = 2.0     # 여는 시간 (턱까지 안 가면 늘린다)
MOTOR_CLOSE_SECONDS = 2.0    # 닫는 시간
MOTOR_KICK_SECONDS = 0.03    # 출발할 때 세게 미는 시간 (약하게 주면 출발을 못 해서)
MOTOR_REVERSE = True         # 열기·닫기 방향이 반대면 True
MOTOR_PWM_HZ = 100           # 세기 1.0 미만일 때 깜빡임 속도. '삐~' 소리가 거슬리면 올려 본다 (예: 1000). 1.0은 조용함
# 서보로 돌아갈 때 (DOOR_KIND = "servo"). 9G 서보: 전원 Pi 5V(2번), GND 6번.
USE_DOOR_SERVO = True        # (예전 설정) DOOR_KIND가 없을 때만 본다
PIN_DOOR_SERVO = 12          # 신호선 → GPIO12 (물리 32번)
DOOR_SERVO_CLOSED_ANGLE = 0  # 닫힘 각도 (모형에 달고 맞춘다)
DOOR_SERVO_OPEN_ANGLE = 90   # 열림 각도
PIN_LED_GREEN = 22
PIN_LED_YELLOW = 23
PIN_LED_RED = 24
PIN_BUZZER = 5               # 소리 신호선 (스피커 모듈 S 또는 능동 부저 S)
# 접근 감지 PIR (SunFounder Motion Sensor, HC-SR501). 사람이 다가오면 로비폰 화면이 켜진다.
USE_OLED = True              # SunFounder 0.96" OLED (SSD1306, I²C). 안 달았으면 False
OLED_I2C_BUS = 1
OLED_I2C_ADDRESS = 0x3C      # i2cdetect -y 1 에 3d로 보이면 0x3D
OLED_COLUMN_OFFSET = 0       # 화면이 2칸 밀려 보이면 2 (SH1106 칩)
USE_STOP_BUTTON = True       # 실물 '시연 끄기' 버튼: 3초 길게 누르면 시연을 끈다. 안 달았으면 False
PIN_STOP_BUTTON = 26         # S → GPIO26 (물리 37번). GPIO16은 이 Pi에서 무언가가 잡고 있어 옮김 (2026-12-05)
STOP_BUTTON_MODULE = True    # 3핀 모듈(V·G·S): V → 3.3V, G → GND(34). 누를 때 HIGH/LOW는 켤 때 자동으로 알아낸다
                             # False: 다리 2개 버튼 (한쪽 GPIO26, 다른 쪽 GND, Pi 내부 풀업)
STOP_HOLD_SECONDS = 3
USE_PIR = True               # PIR을 안 달았으면 False (화면은 늘 켜져 있음)
PIN_PIR = 6                  # OUT → GPIO6 (물리 31번). VCC는 5V, 출력은 3.3V라 Pi에 안전
PRESENCE_HOLD_SECONDS = 10   # 마지막 감지 뒤 이만큼은 화면을 켜 둔다 (깜빡임 방지)
SOUND = "speaker"            # "speaker": Keyestudio 스피커 모듈 (허용·거부 음이 다름) · "buzzer": 능동 부저 모듈

DOOR_OPEN_SECONDS = 3        # 문 열림 유지 시간
SAME_QR_IGNORE_SECONDS = 5   # 같은 QR은 카메라 앞에 있는 동안 한 번만. 5초 넘게 안 보였다가 다시 보이면 다시 읽는다

TRUSTED_KEYS_DIR = HERE / "trusted_keys"   # 허용 택배사 공개키
DB_PATH = HERE / "data" / "lobby.db"       # 출입 기록·사용한 토큰

# 이 로비폰의 이름 (출입 기록에 표시)
LOBBY_ID = "101동 공동현관"
VIRTUAL = False              # 102·103동 가상 로비폰이면 True (python3 -m lobby.main --dong 102)

# 단지 서버 주소. 시연에서는 같은 Pi에서 돌아가므로 127.0.0.1.
# 서버를 다른 컴퓨터로 옮기면 이 주소만 바꾸면 된다. None이면 항상 오프라인.
APT_SERVER_URL = "https://127.0.0.1:5000"
SERVER_TIMEOUT_SECONDS = 1.5
SYNC_INTERVAL_SECONDS = 3    # 서버 연결 확인 + 오프라인 기록 올리기 주기

# 로비폰 화면 (웹). Pi 모니터에서 http://localhost:8000 을 전체 화면으로 연다.
WEB_PORT = 8000
CHECKING_MIN_SECONDS = 0.5   # '확인 중' 화면을 최소한 보여 주는 시간
STEP_SECONDS = 0.35          # 확인 중 화면에서 판정 단계를 하나씩 채우는 간격 (0이면 한꺼번에)
DENIED_SHOW_SECONDS = 4      # 거부 화면을 보여 주는 시간
