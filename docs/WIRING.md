# 배선표 (Fusion HAT+ 없이 Pi GPIO에 직접)

> 2026-12-03 기준. 가진 키트: **Keyestudio ESP32 37 in 1 (KS5006, ESP32 미포함)** · **SunFounder AI Fusion Lab Kit**.
> Fusion HAT+는 쓰지 않는다 (`docs/HANDOFF.md` 결정 기록). 핀 번호는 BCM, 괄호 안은 Pi 헤더의 물리 핀 번호.
> 코드의 핀 설정: 로비 `lobby/config.py`, 세대 `home/config.py`.

## Pi 전원·공통 핀

| 핀 | 물리 핀 |
|---|---|
| 5V | 2, 4 |
| 3.3V | 1, 17 |
| GND | 6, 9, 14, 20, 25, 30, 34, 39 |

**센서 모듈(리드·신호등·부저 모듈)은 VCC를 3.3V에 연결한다.** 그래야 출력 신호도 3.3V라 Pi가 안전하다.
5V가 꼭 필요한 것은 릴레이 모듈(VCC)과 LD2410C뿐이다.

## 101동 공동현관 (로비)

| 부품 | 키트 | 모듈 핀 → Pi |
|---|---|---|
| 문 잠금 **릴레이** | Keyestudio 5V Relay Module | VCC → 5V(2) · GND → GND(6) · S/IN → **GPIO27 (13)** |
| **신호등** | Keyestudio Traffic Lights Module (저항 내장) | G → **GPIO22 (15)** · Y → **GPIO23 (16)** · R → **GPIO24 (18)** · GND → GND(14) |
| **부저** | Keyestudio Active Buzzer (모듈, 트랜지스터 내장) | VCC → 3.3V(1) · GND → GND(9) · S → **GPIO5 (29)** |
| **카메라** | SunFounder Camera Module | CSI 리본 케이블 (전원 끄고 꽂기) |

- 릴레이가 평소에 붙어 있다가 QR 허용 때 떨어지면 `lobby/config.py`의 `RELAY_ACTIVE_HIGH = False`.
- 릴레이 나사 단자(COM·NO)에는 잠금장치가 없으므로 아무것도 안 달아도 된다 (딸깍 + 모듈 LED로 시연).

## 101동 1203호 세대 (실내 배송)

| 부품 | 키트 | 모듈 핀 → Pi |
|---|---|---|
| **도어락 서보** | SunFounder Metal Gear Pro Servo | 주황(신호) → **GPIO16 (36)** · 빨강 → **외부 5V** · 갈색 → 외부 GND **+ Pi GND(34)** |
| **현관문 리드** | Keyestudio Reed Switch Sensor | VCC → 3.3V(17) · GND → GND(20) · S → **GPIO17 (11)** |
| **중문 리드** | SunFounder Reed Switch Module | VCC → 3.3V(17) · GND → GND(25) · DO → **GPIO26 (37)** |
| **부저** | SunFounder Active Buzzer (부품만) | 아래 트랜지스터 회로로 **GPIO20 (38)** |
| 레이더 HLK-LD2410C | (키트에 없음) | VCC → 5V(4) · GND → GND(39) · TX → **GPIO15/RX (10)** · RX → **GPIO14/TX (8)** |
| 무게 매트 HX711 | (키트에 없음) | VCC → 3.3V · GND · DT → **GPIO19 (35)** · SCK → **GPIO13 (33)** |

- `home/config.py`는 `DOORLOCK_KIND = "servo"`. 각도는 `SERVO_LOCKED_ANGLE` / `SERVO_OPEN_ANGLE`(0° / 90°)을 모형에 맞춰 고친다.
- **서보 전원은 따로** (5V 2A 어댑터나 USB 보조배터리). Pi 5V에 물리지 않는다.
  Keyestudio 6구 AA 홀더는 약 9V라 **서보에 쓰면 안 된다.**
- 리드 스위치는 코드에서 "닫힘 = LOW"로 읽는다. 화면에서 열림/닫힘이 반대로 나오면 알려 줄 것 (설정 추가).
- 레이더·무게 매트가 없으면 세대 모듈은 그 값만 테스트 패널의 **비상용 센서 값**으로 넣는다.

### 부품만 있는 부저(SunFounder) 구동 회로

Pi 핀은 전류가 약해서(약 16mA) 부저를 직접 울리지 않는다. 키트의 S8050과 1kΩ로:

```
GPIO20 ── 1kΩ ── S8050 B(가운데)
                 S8050 E ── GND
3.3V(또는 5V) ── 부저 + ── 부저 − ── S8050 C
```
S8050 다리 순서는 평평한 면을 보고 왼쪽부터 E·B·C.

## 남는 부품 (예비)

SunFounder 릴레이(부품만, 구동 회로 필요) · SunFounder 서보 1개 · Keyestudio 9G 서보 ·
Keyestudio 홀 센서(리드 대용) · PIR 2개 · 초음파(SR01, HC-SR04) · 박막 압력 센서(아날로그, ADC 필요) ·
DS1307 시계 · RFID(기존 카드 방식 비교 시연용).
