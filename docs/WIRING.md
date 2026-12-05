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
5V가 필요한 것은 PIR(VCC)과 서보 전원이다.

## 101동 공동현관 (로비)

| 부품 | 키트 | 모듈 핀 → Pi |
|---|---|---|
| **신호등** | Keyestudio Traffic Lights Module (저항 내장) | G → **GPIO22 (15)** · Y → **GPIO23 (16)** · R → **GPIO24 (18)** · V → 3.3V(17) · GND → GND(14) |
| **스피커** | Keyestudio Speaker Module | V → 3.3V(1) (소리가 작으면 5V(4)) · G → GND(9) · S → **GPIO5 (29)** |
| **접근 감지 PIR** | SunFounder Motion Sensor (HC-SR501) | VCC → 5V(4) · GND → GND(25) · OUT → **GPIO6 (31)** |
| **문 모터** | Keyestudio 130 Motor 모듈 (KS0347, HR1124S 드라이버) | G → GND(6) · V → 5V(2) · IN+ → **GPIO12 (32)** · IN- → **GPIO13 (33)** |
| **OLED 화면** | SunFounder 0.96" OLED (SSD1306, I²C) | GND → GND(20) · VCC → **3.3V(1)** (스피커와 브레드보드로 나눠 씀) · SDA → **GPIO2 (3)** · SCL → **GPIO3 (5)** |
| **시연 끄기 버튼** | 3핀 버튼 모듈 (V·G·S) | V → 3.3V(1, 브레드보드로 스피커·OLED와 나눠 씀) · G → GND(39) · S → **GPIO26 (37)** |
| (문 서보, 예전) | Keyestudio 9G 90° Servo (SG90) | 주황/노랑(신호) → GPIO12 (32) · 빨강 → 5V(2) · 갈색 → GND(6) — `DOOR_KIND = "servo"` |
| **카메라** | SunFounder Camera Module | CSI 리본 케이블 (전원 끄고 꽂기) |

- 배선 점검: `python3 -m lobby.parts_test` (부품을 하나씩 1초 켬. `relay`처럼 이름을 주면 그것만).
- **릴레이는 뺐다** (`USE_RELAY = False`). 전기 잠금장치가 없어 문은 서보가 연다. 실제 구조에서는 이 자리에 릴레이 + 전기 잠금장치.
  다시 달면 Keyestudio 릴레이 모듈 S → GPIO27(13), `USE_RELAY = True` (반대로 동작하면 `RELAY_ACTIVE_HIGH = False`).
- 소리는 `lobby/config.py`의 `SOUND = "speaker"` (허용 "띠-리링", 거부 "삐-삐"). 능동 부저 모듈로 바꾸면 `"buzzer"`. 음량은 모듈의 파란 다이얼.
- PIR: 사람이 다가오면 로비폰 화면이 켜지고, 마지막 감지 10초 뒤 어두워진다 (`PRESENCE_HOLD_SECONDS`).
  화면 아래 막대: 감지 중이면 초록으로 가득, 감지가 끝나면 "N초 뒤 화면이 어두워져요"와 함께 줄어든다. 안 달았으면 `USE_PIR = False`.
  로비폰 화면 위쪽 **자동 꺼짐 멈춤** 버튼: 누르면 사람이 없어도 화면을 켜 둔다 (파란 막대). 다시 누르면 원래대로. 로비폰을 다시 켜면 풀린다.
  감지 거리는 최대 약 7m라 책상 모형에는 너무 멀다: 감도 다이얼(Sx)을 최소로, 돔 둘레를 종이 원통으로 가려 앞만 보게 한다.
  유지 다이얼(Tx)도 최소(약 3초), 점퍼는 H(반복 감지). 켠 뒤 1분쯤은 안정화 중이라 아무렇게나 감지할 수 있다.
- **문 모터** (2026-12-04~, `DOOR_KIND = "motor"`): 130 모터가 기어로 문 축을 돌린다. 각도를 못 정해서
  **정해진 시간만큼** 돌린다: 출발 때 0.03초 세게(`MOTOR_KICK_SECONDS`) → 세기 `MOTOR_SPEED`로 `MOTOR_OPEN_SECONDS` → 멈춤.
  3초 뒤 반대 방향으로 `MOTOR_CLOSE_SECONDS`. Pi를 켤 때 한 번 닫는 쪽으로 밀어 위치를 맞춘다.
  - 지금 기어는 큰 기어가 모터 쪽이라 문 축이 모터보다 약 2.5배 빠르다. 그래서 **멈춤턱**(열림·닫힘 위치에 볼트·금속판)을 달고,
    약하게 살짝 길게 밀어 턱에 닿게 한다. 그러면 몇 바퀴를 돌든 같은 자리에 멈춘다.
  - 맞추기: `python3 -m lobby.parts_test motor` (o 열기 · c 닫기 · s 세기 · t 여는 시간 · u 닫는 시간 · r 방향). 끝나면 적을 값을 보여 준다.
  - 너무 빠르면 세기를 낮추거나 V를 3.3V로 (1·17번은 스피커·신호등이 써서 브레드보드로 나눠 씀). 움직일 때 Pi가 재부팅되면 외부 5V + GND 공통.
  - 위치가 자꾸 어긋나면 예비 Keyestudio 홀 센서 + 자석으로 닫힘 위치를 감지하게 바꿀 수 있다 (아직 없음).
- **OLED** (`USE_OLED = True`): 기다릴 때 "101동 공동현관 / QR을 비춰 주세요", QR을 읽으면 "확인 중…", 그다음 허용·거부 문구.
  - VCC는 **3.3V**로. 5V로 주면 모듈의 I²C 풀업이 5V가 되어 Pi GPIO2·3에 위험할 수 있다.
    3.3V 핀(1·17)은 스피커·신호등이 쓰고 있어서 브레드보드 + 줄에서 나눠 쓴다 (OLED는 20mA쯤이라 충분).
  - 처음 한 번: `sudo raspi-config nonint do_i2c 0` → 재부팅, `sudo apt install -y python3-smbus i2c-tools`.
  - 확인: `i2cdetect -y 1`에 `3c`(또는 `3d` → `OLED_I2C_ADDRESS = 0x3D`). 점검: `python3 -m lobby.parts_test oled`.
  - 글자가 2칸 밀려 보이면 SH1106 칩이라 `OLED_COLUMN_OFFSET = 2`. 한글이 □로 나오면 `fonts-noto-cjk` 설치.
  - OLED가 없거나 선이 빠져도 출입은 그대로 된다 (터미널에 "OLED를 쓸 수 없어요"만 뜬다).
- **시연 끄기** (`USE_STOP_BUTTON = True`): 버튼을 **3초 길게** 누르면 OLED에 "시연을 끕니다" → 서버·전체 화면 브라우저를 정리하고 끈다.
  짧게 누르면 아무 일도 없다. 누를 때 S가 HIGH인지 LOW인지는 모듈마다 달라서 **켤 때 자동으로 알아낸다**
  (켤 때 버튼을 누르고 있지 않을 것). 점검: 데드락 메뉴 **끄기 버튼 10초**.
  V는 꼭 **3.3V** (5V면 S도 5V가 되어 Pi 핀이 위험). 다리 2개 버튼이면 GPIO26·GND에만 꽂고 `STOP_BUTTON_MODULE = False`.
  - 버튼이 없어도 **로비폰 화면 왼쪽 위 구석(동 이름)을 3초** 누르면 "시연을 끌까요?" 창이 뜬다.
    Pi 모니터에서만 동작한다 (핫스팟에 붙은 관객 폰·iPad는 못 끈다, `/api/stop`은 127.0.0.1만).
  - 둘 다 `common/demo_stop.py` → 부모 run.py에 SIGTERM → Ctrl+C와 같은 정리. 데드락 메뉴의 '시연 끄기'도 같은 결과.
- 문 서보 (예전, `DOOR_KIND = "servo"`): QR 허용 때 열림 각도로 돌고 3초 뒤 닫힌다. 각도는 `DOOR_SERVO_CLOSED_ANGLE` / `DOOR_SERVO_OPEN_ANGLE`(0° / 90°),
  안 달았으면 `USE_DOOR_SERVO = False`. 점검: `python3 -m lobby.parts_test servo`.
  9G 서보 1개는 Pi 5V(2번)로 충분하다. 움직일 때 Pi가 재부팅되면 외부 5V로 바꾸고 GND만 Pi와 묶는다.

## 101동 1203호 세대 도어락 → ESP32 (Wi-Fi로 Pi와 연동)

세대 도어락은 **ESP32-WROOM-32E**가 맡는다 (`esp32/doorlock/doorlock.ino`). 보드는 **HG ESP32 DevKit V4**
(Espressif ESP32-DevKitC V4와 같은 38핀 배치). 쓰는 핀 25·26·27·GND·13이 **왼쪽 줄에 모여 있다**
(USB를 아래로 두고 칩을 위로 볼 때 왼쪽 줄, 위에서부터 3V3 · EN · VP · VN · **34** · 35 · **32 · 33 · 25 · 26 · 27** · 14 · 12 · **GND · 13** · D2 · D3 · CMD · 5V). QR 확인·배송 판정은 그대로 Pi(`home/`)가 하고,
ESP32는 0.2초마다 `POST http://<Pi>:8200/api/io`로 리드 스위치 값을 보내고 돌아온 `locked`·`buzzer`대로 서보·부저를 움직인다.
Pi와 끊기면 잠금 유지 + 부저 끔. Pi 쪽 설정은 `home/config.py`의 `HOME_IO = "esp32"`(기본).

| 부품 | 키트 | 모듈 핀 → ESP32 |
|---|---|---|
| **도어락 서보** | SunFounder Metal Gear Pro Servo | 주황(신호) → **GPIO13** · 빨강 → **외부 5V** · 갈색 → 외부 GND **+ ESP32 GND** |
| **현관문 리드** | Keyestudio Reed Switch Sensor | VCC → 3V3 · GND → GND · S → **GPIO25** |
| **중문 리드** (지금 안 씀) | SunFounder Reed Switch Module | VCC → 3V3 · GND → GND · DO → **GPIO26** (스케치 `USE_INNER_REED`) |
| **초음파 (현관 구역)** | Keyestudio SR01 | VCC → **3V3** · GND → GND · Trig → **GPIO32** · Echo → **GPIO33** |
| **무게 매트 (택배 놓임)** | 박막 압력 센서 | 선 2개짜리: 한쪽 → **3V3**, 다른 쪽 → **GPIO34** + 10kΩ → GND. 모듈(V·G·S/AO)이면 V → 3V3 · G → GND · S → **GPIO34** |
| **부저** | SunFounder Active Buzzer (부품만) | 아래 트랜지스터 회로로 **GPIO27** |
| ESP32 전원 | — | USB (보조배터리나 Pi USB 포트) |

- **방향 B (2026-12-05)**: 세대 문은 공동현관과 같은 **Pi 모터 문**을 함께 쓴다 (스케치 `USE_SERVO = false`).
  도어락 택배 QR이 통과하면 세대 모듈이 로비폰 `POST :8000/api/door/open`(Pi 안에서만)으로 모터 문을 3초 연다
  (`home/config.py` `SHARED_LOBBY_DOOR`). 현관문 상태는 문틀의 **홀 센서 + 문짝 자석**(GPIO25)으로 읽는다.
  중문은 없고, **초음파 거리 기준선**으로 "거실 쪽 진입"을 본다 (`USE_INNER_REED = false`). 실제 제품의 mmWave 레이더 자리.
  - 초음파는 거실 쪽 벽에서 현관문을 바라보게 둔다. 구역 기준은 `home/config.py`:
    `ULTRASONIC_LINE_CM`(이보다 가까우면 선 넘음 → 위반), `ULTRASONIC_EMPTY_CM`(이보다 멀면 비어 있음, 센서~현관문 거리보다 조금 짧게).
  - 시리얼 모니터에 1초마다 `[센서] 현관문 … · 거리 …cm`가 찍힌다. 손을 넣어 보며 두 값을 정한다.
  - 와이파이 없이 배선부터 할 때는 스케치의 `SENSOR_TEST_ONLY = true` (기본): 0.5초마다 `[시험] 현관문 … · 거리 …cm`,
    켤 때 부저 0.2초. 배선이 끝나면 `false`로 바꿔 다시 업로드하고 Pi에 연결한다.
  - 무게 매트 배선 그림: [`wiring_pressure.svg`](wiring_pressure.svg). 저울이 아니라 '놓였나'를 본다. 시리얼 모니터의 `압력` 값(0~4095)을 보고 `home/config.py`의
    `PRESSURE_INVERT`(누를수록 값이 작아지는 모듈이면 True, 지금 모듈), `PRESSURE_ZERO_RAW`(빈 매트 값보다 조금 크게), `PRESSURE_G_PER_RAW`(상자를 올렸을 때 200g 넘게)를 맞춘다.
    GPIO34는 와이파이와 함께 쓸 수 있는 아날로그 핀(32~39) 중 하나다.
  - SR01은 3.3V 전원이면 Echo도 3.3V라 ESP32에 바로 꽂는다. 3.3V에서 거리가 안 나오면(-1만) 5V 전원 + Echo에 저항 분압(1kΩ/2kΩ).
- 핀을 바꾸면 스케치 위쪽 `PIN_...`만 고친다. GPIO 0·2·5·12·15(부팅 핀)와 34~39(입력 전용)는 출력에 쓰지 않는다.
- 서보 각도는 스케치의 `SERVO_LOCKED_ANGLE` / `SERVO_OPEN_ANGLE`(0° / 90°)을 모형에 맞춘다.
- **서보 전원은 따로** (5V 2A 어댑터나 USB 보조배터리). ESP32 3V3·5V 핀에 물리지 않는다.
  Keyestudio 6구 AA 홀더는 약 9V라 **서보에 쓰면 안 된다.**
- 리드 스위치는 "자석 붙음(닫힘) = LOW"로 읽는다. 화면에서 열림/닫힘이 반대면 스케치의 `REED_CLOSED_LEVEL`을 `HIGH`로.
- 레이더(구역)·무게 매트는 아직 정하지 않았다. 그 값은 테스트 패널의 **비상용 센서 값**으로 넣는다.
  ESP32가 붙어 있는 동안 현관문·중문 값은 ESP32가 0.2초마다 덮어쓰므로 패널로 바꿔도 곧 돌아온다.

### 부품만 있는 부저(SunFounder) 구동 회로

ESP32 핀은 전류가 약해서 부저를 직접 울리지 않는다. 키트의 S8050과 1kΩ로 (그림: [`wiring_buzzer.svg`](wiring_buzzer.svg)):

```
GPIO27 ── 1kΩ ── S8050 B(가운데)
                 S8050 E ── GND
3V3(또는 5V) ── 부저 + ── 부저 − ── S8050 C
```
S8050 다리 순서는 평평한 면을 보고 왼쪽부터 E·B·C.

**'딸깍'만 나면 수동 부저**다 (밑면에 초록 기판). 스케치의 `BUZZER_PASSIVE = true`(기본)면 2.7kHz로 울린다.
밑면이 까맣게 막힌 능동 부저면 `false`.

### 처음 연결하기

1. Arduino IDE → 보드 매니저에서 **esp32 (Espressif)** 설치, 보드는 **ESP32 Dev Module**.
   포트가 안 보이면 보드의 USB 칩(CP2102 또는 CH340, 칩 글씨로 확인) 드라이버를 설치한다.
   업로드가 `Connecting....`에서 멈추면 **BOOT 버튼을 누른 채** 기다렸다가 `Writing`이 뜨면 뗀다.
2. 라이브러리 매니저에서 **ESP32Servo** (Kevin Harrington) 설치.
3. 스케치 위쪽 `WIFI_SSID`·`WIFI_PASSWORD`·`PI_HOST`를 맞춘다.
   `run.py --hotspot`이면 기본값(`DEADLOCK-DEMO` / `12345678` / `10.42.0.1`) 그대로.
   학교 와이파이면 Pi에서 `hostname -I`로 본 주소를 `PI_HOST`에.
4. 업로드 → 시리얼 모니터(115200)에 `[와이파이] 연결됨`이 뜨고, 발표자 화면 실내 배송 센서 칸의 "(가상)"이 사라지면 연결된 것.
5. Pi에서 `python3 run.py`를 켠 상태로 테스트 패널에서 도어락 택배 QR → 서보가 3초 열렸다 잠긴다.

## 남는 부품 (예비)

SunFounder 릴레이(부품만, 구동 회로 필요) · SunFounder 서보 1개 · Keyestudio 9G 서보 (공동현관에서 뺀 것 포함) ·
Keyestudio 홀 센서(리드 대용) · PIR 2개 · 초음파(SR01, HC-SR04) · 박막 압력 센서(아날로그, ADC 필요) ·
DS1307 시계 · RFID(기존 카드 방식 비교 시연용).

- 시계 모듈: 짧은 택배 QR은 로비폰 시계로 만료를 판정한다. Pi는 RTC가 없어 오프라인 재부팅 시 시각이 틀릴 수 있다.
  DS1307 모듈은 I²C 풀업이 5V에 걸린 경우가 많아 **Pi GPIO에 그대로 물리면 위험하다** (풀업 확인 또는 제거). 새로 산다면 3.3V로 동작하는 DS3231.
