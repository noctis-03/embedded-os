"""세대 모듈 설정. 부품 핀·기준값은 여기서만 바꾼다 (BCM 번호).

시연 집: 101동 1203호 (모형 현관문 + 중문 + 현관 구역 + 거실 경계)
"""
from pathlib import Path

from common import complex as cx

DONG, HO = cx.HOME_DONG, cx.HOME_HO
WEB_PORT = cx.HOME_PORT
APT_URL = "https://127.0.0.1:5000"
DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = DATA_DIR / "home.db"
TRUSTED_KEYS_DIR = Path(__file__).resolve().parent.parent / "lobby" / "trusted_keys"

# ---- 판정 기준 (기획서 판정 규칙) ----
DWELL_WARN_SECONDS = 60          # 현관 체류가 이보다 길면 '주의'
DOOR_LEFT_OPEN_SECONDS = 10      # 기사가 나갔는데 문이 이만큼 열려 있으면 '문 열림 방치'
UNLOCK_TIMEOUT_SECONDS = 60      # 도어락이 열렸는데 이 시간 안에 문을 안 열면 다시 잠금
PLACED_MIN_GRAMS = 200           # 무게 매트가 이 이상 늘면 '택배 놓임'
RELAY_OPEN_SECONDS = 3           # 도어락을 열어 두는 시간 (릴레이·서보 공통)

# ---- 레이더 HLK-LD2410C (거실 벽에 현관을 바라보게 설치) ----
RADAR_PORT = "/dev/serial0"      # Pi UART (TX=GPIO14, RX=GPIO15), 115200bps
RADAR_ENTRY_MIN_CM = 180         # 레이더에서 이보다 멀면 현관, 가까우면 거실

# ---- 초음파 SR01 (모형에서 mmWave 레이더 대체, ESP32가 잰다) ----
# 거실 쪽 벽에서 현관(현관문)을 바라보게 둔다. 센서에서 잰 거리로 구역을 나눈다.
#   0 ─── LINE ───────── EMPTY ─── (현관문)
#   거실 쪽(선 넘음 = 위반) │ 현관(정상) │ 아무도 없음
ULTRASONIC_LINE_CM = 12          # 이보다 가까우면 거실 쪽 (기준선 = 중문). 모형에서 잰 값 (2026-12-05)
ULTRASONIC_EMPTY_CM = 22         # 이보다 멀거나 반사가 없으면 비어 있음. 모형: 비었을 때 25.2~25.6cm (2026-12-05)
ULTRASONIC_STEADY = 2            # 같은 구역이 이만큼 연달아 나와야 바꾼다 (0.2초 간격 → 0.4초, 튀는 값 무시)

# ---- 박막 압력 센서 = 모형의 무게 매트 (ESP32 GPIO34, 값 0~4095) ----
# 저울이 아니라 '놓였나'를 본다. 화면의 kg은 대략값: (값 - 영점) × 배율.
PRESSURE_INVERT = True           # 이 모듈은 누를수록 값이 작아진다(빈 매트 4095) → 4095 - 값으로 뒤집어 읽는다
PRESSURE_AUTO_ZERO = True        # 빈 매트 값을 Pi가 스스로 기억 (켤 때 매트를 비워 두기). False면 빈 매트 = 4095(뒤집으면 0)
PRESSURE_ZERO_RAW = 40           # 빈 매트에서 흔들리는 폭보다 조금 크게 (뒤집은 값 기준. 시리얼 모니터 '압력'으로 확인)
PRESSURE_G_PER_RAW = 4.0         # 값 1당 g. 클수록 민감하다: 지금은 빈 매트보다 약 90 내려가면 '놓임'(200g)
                                 #   (예전 1.0 → 300 내려가야 놓임. 2026-12-05 더 민감하게)

# ---- 방향 B: 세대 문 = 공동현관 모터 문 (같은 Pi의 로비폰이 돌린다) ----
SHARED_LOBBY_DOOR = True         # 도어락 택배 QR이 통과하면 공동현관 모터 문도 연다
LOBBY_DOOR_URL = "http://127.0.0.1:8000/api/door/open"

# ---- 세대 부품을 누가 맡나 ----
# "esp32": 세대 도어락 ESP32가 Wi-Fi로 리드 스위치·초음파·부저(·서보)를 맡는다 (esp32/doorlock/). 기본.
# "gpio" : Pi GPIO에 직접 (python3 -m home.main --gpio 일 때만). 아래 핀 설정을 쓴다.
HOME_IO = "esp32"
ESP32_TIMEOUT_SECONDS = 3        # 이 시간 동안 ESP32 연락이 없으면 끊긴 것으로 본다

# ---- GPIO (BCM) · 로비 부품(릴레이 27, LED 22·23·24, 부저 5)·UART 14/15·I2C 2/3과 겹치지 않게 ----
DOOR_REED_PIN = 17               # 현관문 리드 스위치 (닫힘 = 자석 붙음 = LOW)
INNER_REED_PIN = 26              # 중문 리드 스위치 (HOME_IO = "gpio"일 때만. 로비 시연 끄기 버튼과 겹침)
DOORLOCK_RELAY_PIN = 16          # 모형 도어락 신호선 (릴레이 IN 또는 서보 신호선)
# 공동현관 = Keyestudio 릴레이 모듈(로비 GPIO27). 솔레노이드 잠금장치가 없어서 세대 도어락은 서보
# (SunFounder Metal Gear Pro Servo). 릴레이로 바꾸려면 "relay".
DOORLOCK_KIND = "servo"          # "servo" 또는 "relay"
SERVO_LOCKED_ANGLE = 0           # (서보일 때) 잠김 각도 (모형에 달고 맞춘다)
SERVO_OPEN_ANGLE = 90            # (서보일 때) 열림 각도
# 서보 전원(5V)은 따로 주고 GND만 Pi와 묶는다. 금속 기어 서보는 전류가 커서 Pi 5V에 물리지 않는다.
BUZZER_PIN = 20                  # 능동 부저
HX711_DOUT_PIN = 19              # 무게 매트 로드셀 앰프 (선택)
HX711_SCK_PIN = 13
HX711_GRAMS_PER_UNIT = 0.0024    # 보정값: 아는 무게를 올려 맞춘다
