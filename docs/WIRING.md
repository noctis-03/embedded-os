# 배선표 (공동현관 Pi · 세대 도어락 ESP32)

> 2026-12-03 기준. 가진 키트: **Keyestudio ESP32 37 in 1 (KS5006, ESP32 미포함)** · **SunFounder AI Fusion Lab Kit**.
> Fusion HAT+는 쓰지 않는다 (`docs/HANDOFF.md` 결정 기록). 핀 번호는 BCM, 괄호 안은 Pi 헤더의 물리 핀 번호.
> 공동현관은 **Pi**, 세대 도어락은 **ESP32**(Wi-Fi). 핀 설정: 로비 `lobby/config.py`, 세대 `esp32/doorlock/doorlock.ino`.

## Pi 전원·공통 핀

| 핀 | 물리 핀 |
|---|---|
| 5V | 2, 4 |
| 3.3V | 1, 17 |
| GND | 6, 9, 14, 20, 25, 30, 34, 39 |

**센서 모듈(리드·신호등·부저 모듈)은 VCC를 3.3V(ESP32는 3V3)에 연결한다.** 그래야 출력 신호도 3.3V라 Pi가 안전하다.
5V가 꼭 필요한 것은 릴레이 모듈(VCC)뿐이다.

## 101동 공동현관 (로비)

| 부품 | 키트 | 모듈 핀 → Pi |
|---|---|---|
| 문 잠금 **릴레이** | Keyestudio 5V Relay Module | VCC → 5V(2) · GND → GND(6) · S/IN → **GPIO27 (13)** |
| **신호등** | Keyestudio Traffic Lights Module (저항 내장) | G → **GPIO22 (15)** · Y → **GPIO23 (16)** · R → **GPIO24 (18)** · V → 3.3V(17) · GND → GND(14) |
| **스피커** | Keyestudio Speaker Module | V → 3.3V(1) (소리가 작으면 5V(4)) · G → GND(9) · S → **GPIO5 (29)** |
| **접근 감지 PIR** | SunFounder Motion Sensor (HC-SR501) | VCC → 5V(4) · GND → GND(25) · OUT → **GPIO6 (31)** |
| **문 서보** | Keyestudio 9G 90° Servo (SG90) | 주황/노랑(신호) → **GPIO12 (32)** · 빨강 → 5V (아래 전원 참고) · 갈색 → GND(30) |
| **카메라** | SunFounder Camera Module | CSI 리본 케이블 (전원 끄고 꽂기) |

- 배선 점검: `python3 -m lobby.parts_test` (부품을 하나씩 1초 켬. `relay`처럼 이름을 주면 그것만).
- 릴레이가 평소에 붙어 있다가 QR 허용 때 떨어지면 `lobby/config.py`의 `RELAY_ACTIVE_HIGH = False`.
- 소리는 `lobby/config.py`의 `SOUND = "speaker"` (허용 "띠-리링", 거부 "삐-삐"). 능동 부저 모듈로 바꾸면 `"buzzer"`. 음량은 모듈의 파란 다이얼.
- PIR: 사람이 다가오면 로비폰 화면이 켜지고, 마지막 감지 10초 뒤 어두워진다 (`PRESENCE_HOLD_SECONDS`).
  화면 아래 막대: 감지 중이면 초록으로 가득, 감지가 끝나면 "N초 뒤 화면이 어두워져요"와 함께 줄어든다. 안 달았으면 `USE_PIR = False`.
  감지 거리는 최대 약 7m라 책상 모형에는 너무 멀다: 감도 다이얼(Sx)을 최소로, 돔 둘레를 종이 원통으로 가려 앞만 보게 한다.
  유지 다이얼(Tx)도 최소(약 3초), 점퍼는 H(반복 감지). 켠 뒤 1분쯤은 안정화 중이라 아무렇게나 감지할 수 있다.
- 문 서보: QR 허용 때 릴레이와 함께 열림 각도로 돌고 3초 뒤 닫힌다. 각도는 `DOOR_SERVO_CLOSED_ANGLE` / `DOOR_SERVO_OPEN_ANGLE`(0° / 90°),
  안 달았으면 `USE_DOOR_SERVO = False`. 점검: `python3 -m lobby.parts_test servo`.
  전원: Pi 5V 핀(2·4번)은 릴레이·PIR이 쓰고 있다. **외부 5V**(보조배터리 USB 등)를 쓰고 GND를 Pi와 묶는 게 안전하다.
  9G 서보 1개라면 브레드보드 +줄에 Pi 4번(5V)을 연결해 PIR과 나눠 써도 되지만, 움직일 때 Pi가 재부팅되면 외부 전원으로 바꾼다.
  (브레드보드는 같은 번호 열의 세로 5칸이 이어져 있으니 커넥터를 세로로 꽂지 않는다.)
- 릴레이 나사 단자(COM·NO)에는 잠금장치가 없으므로 아무것도 안 달아도 된다 (딸깍 + 모듈 LED로 시연).

## 101동 1203호 세대 도어락 → ESP32 (Wi-Fi로 Pi와 연동)

세대 도어락은 **ESP32-WROOM-32E**가 맡는다 (`esp32/doorlock/doorlock.ino`). QR 확인·배송 판정은 그대로 Pi(`home/`)가 하고,
ESP32는 0.2초마다 `POST http://<Pi>:8200/api/io`로 리드 스위치 값을 보내고 돌아온 `locked`·`buzzer`대로 서보·부저를 움직인다.
Pi와 끊기면 잠금 유지 + 부저 끔. Pi 쪽 설정은 `home/config.py`의 `HOME_IO = "esp32"`(기본).

| 부품 | 키트 | 모듈 핀 → ESP32 |
|---|---|---|
| **도어락 서보** | SunFounder Metal Gear Pro Servo | 주황(신호) → **GPIO13** · 빨강 → **외부 5V** · 갈색 → 외부 GND **+ ESP32 GND** |
| **현관문 리드** | Keyestudio Reed Switch Sensor | VCC → 3V3 · GND → GND · S → **GPIO25** |
| **중문 리드** | SunFounder Reed Switch Module | VCC → 3V3 · GND → GND · DO → **GPIO26** |
| **부저** | SunFounder Active Buzzer (부품만) | 아래 트랜지스터 회로로 **GPIO27** |
| ESP32 전원 | — | USB (보조배터리나 Pi USB 포트) |

- 핀을 바꾸면 스케치 위쪽 `PIN_...`만 고친다. GPIO 0·2·5·12·15(부팅 핀)와 34~39(입력 전용)는 출력에 쓰지 않는다.
- 서보 각도는 스케치의 `SERVO_LOCKED_ANGLE` / `SERVO_OPEN_ANGLE`(0° / 90°)을 모형에 맞춘다.
- **서보 전원은 따로** (5V 2A 어댑터나 USB 보조배터리). ESP32 3V3·5V 핀에 물리지 않는다.
  Keyestudio 6구 AA 홀더는 약 9V라 **서보에 쓰면 안 된다.**
- 리드 스위치는 "자석 붙음(닫힘) = LOW"로 읽는다. 화면에서 열림/닫힘이 반대면 스케치의 `REED_CLOSED_LEVEL`을 `HIGH`로.
- 레이더(구역)·무게 매트는 아직 정하지 않았다. 그 값은 테스트 패널의 **비상용 센서 값**으로 넣는다.
  ESP32가 붙어 있는 동안 현관문·중문 값은 ESP32가 0.2초마다 덮어쓰므로 패널로 바꿔도 곧 돌아온다.

### 부품만 있는 부저(SunFounder) 구동 회로

ESP32 핀은 전류가 약해서 부저를 직접 울리지 않는다. 키트의 S8050과 1kΩ로:

```
GPIO27 ── 1kΩ ── S8050 B(가운데)
                 S8050 E ── GND
3V3(또는 5V) ── 부저 + ── 부저 − ── S8050 C
```
S8050 다리 순서는 평평한 면을 보고 왼쪽부터 E·B·C.

### 처음 연결하기

1. Arduino IDE → 보드 매니저에서 **esp32 (Espressif)** 설치, 보드는 **ESP32 Dev Module**.
2. 라이브러리 매니저에서 **ESP32Servo** (Kevin Harrington) 설치.
3. 스케치 위쪽 `WIFI_SSID`·`WIFI_PASSWORD`·`PI_HOST`를 맞춘다.
   `run.py --hotspot`이면 기본값(`DEADLOCK-DEMO` / `deadlock1234` / `10.42.0.1`) 그대로.
   학교 와이파이면 Pi에서 `hostname -I`로 본 주소를 `PI_HOST`에.
4. 업로드 → 시리얼 모니터(115200)에 `[와이파이] 연결됨`이 뜨고, 발표자 화면 실내 배송 센서 칸의 "(가상)"이 사라지면 연결된 것.
5. Pi에서 `python3 run.py`를 켠 상태로 테스트 패널에서 도어락 택배 QR → 서보가 3초 열렸다 잠긴다.

## 남는 부품 (예비)

SunFounder 릴레이(부품만, 구동 회로 필요) · SunFounder 서보 1개 · Keyestudio 9G 서보 ·
Keyestudio 홀 센서(리드 대용) · PIR 2개 · 초음파(SR01, HC-SR04) · 박막 압력 센서(아날로그, ADC 필요) ·
DS1307 시계 · RFID(기존 카드 방식 비교 시연용).
