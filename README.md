# 비밀번호 없는 공동현관 출입 시스템 (팀 데드락)

라즈베리파이 한 대에서 세 역할을 별도 프로그램으로 실행한다. 실제 구조에서는 각각 다른 장비라고 가정하고, 서로 HTTP로만 통신한다.

| 폴더 | 역할 | 실제 구조 |
|---|---|---|
| `lobby/` | 로비폰: QR 인식·검증, 문 제어, 로비폰 화면(웹), 오프라인 기록·동기화 | 공동현관 단말 |
| `apt_server/` | 단지 서버: 방문자 초대·기기 등록, 토큰 상태, 출입 기록 화면 | 관리사무소 서버 |
| `courier_server/` | 택배사 서버: 택배 QR 서명·발급 (개인키 보관) | 택배회사 서버 |
| `common/` | QR 토큰 형식·서명·검증 공통 코드 | — |
| `devtools/` | 테스트 패널: 버튼으로 상황별 QR 보내기 (개발·시연 도구) | — |
| `run.py` | 위 프로그램을 한 번에 실행 | — |

로비폰은 택배사 **공개키만** 읽는다. 택배사 개인키(`courier_server/keys/`)는 로비폰 코드에서 열지 않는다.

## 1. 설치 (한 번만)

**개발 컴퓨터 (WSL)**
```
sudo apt install -y python3-venv git gh fonts-noto-cjk
gh repo clone noctis-03/embedded-os && cd embedded-os
python3 -m venv .venv && source .venv/bin/activate
pip install cryptography "qrcode[pil]" flask requests
```
(새 터미널마다 `cd ~/embedded-os && source .venv/bin/activate`)

**라즈베리파이**
```
sudo apt install -y python3-cryptography python3-qrcode python3-pil python3-opencv \
    python3-picamera2 python3-gpiozero python3-flask python3-requests libzbar0t64 fonts-noto-cjk
pip install --break-system-packages pyzbar
```
`fonts-noto-cjk`는 로비폰 화면의 한글 글꼴이다 (인터넷 없이도 한글이 보이게).

## 2. 실행: 명령 하나

```
python3 run.py               # 서버 + 로비폰 + 테스트 패널, 브라우저 자동으로 열림
python3 run.py --camera      # Pi: 카메라로 QR 읽기 + 부품 제어 (테스트 패널도 함께)
python3 run.py --kiosk       # Pi: 로비폰 화면을 전체 화면으로 (시연)
```
처음 실행하면 택배사 키와 HTTPS 인증서를 자동으로 만든다. 끄기는 Ctrl+C.

**모든 기기는 주소 하나로 들어와서 역할을 고른다:** `https://<Pi 주소>:5000`
(WSL·Pi 자기 자신에서는 `https://localhost:5000`. 처음 접속 시 보안 경고 → "고급 → 계속 진행", 시연용 자체 인증서)

| 역할 | 화면 주소 | 하는 일 |
|---|---|---|
| 입주민 | `/home` (`/home/101/1204`처럼 세대 변경) | 방문자 초대 → QR로 전달, 입장 알림, 초대 취소 |
| 방문자 | `/visit` → `/v/<초대>` | 받은 초대 열기, 30초마다 바뀌는 QR 표시 |
| 택배기사 | `/courier` | 배송지 입력 → 택배사 서버가 서명한 QR 표시 |
| 로비폰 | `http://<Pi 주소>:8000` | 공동현관 모니터 (Pi에서는 `--kiosk`로 자동) |
| 발표자 (iPad) | `/present` | 참여 QR·와이파이, 참여한 기기, 상황별 시연(테스트 패널) → **관리사무소 시연** / **택배사 시연** |
| 관리사무소 시연 | `/present/office` | 3D 현황 + 출입 기록 · 방문 초대 · 택배 상태(폐기) · 기기 (예전 `/admin`·`/admin/3d`) |
| 택배사 시연 | `/present/courier` | 배송 일정표 (만드는 중) |
| 테스트 패널 | `http://<Pi 주소>:8100` | 버튼으로 상황별 QR 보내기 |

역할 선택 화면(`/`)은 폰 전용이다: 입주민·방문자·택배기사 중 고르고, 입주민은 동·층·호를 골라 들어간다
(마지막에 고른 세대를 기억). 운영 화면(3D·기록·테스트 패널·로비폰)은 발표자 iPad(`/present`)에서 연다.
각 화면 위의 "← 역할 바꾸기"로 돌아간다.

**프로그램 구성** (`run.py`가 모두 켠다): 단지 서버 :5000 · 택배사 서버 :7000 (개인키 보관, 택배기사 화면은 단지 서버를 거쳐 요청) · 로비폰 101동 :8000 · 102동 :8001 · 103동 :8002 · 테스트 패널 :8100

**단지 3개 동**: 101동 로비폰만 실제 기기(Pi + 카메라 + 문 릴레이)이고, 102·103동은 같은 Pi에서 도는
**가상 로비폰**(같은 로비폰 프로그램을 `--dong 102 --input web`으로 실행, 카메라·부품 없음)이다.
테스트 패널 위쪽에서 QR을 보낼 로비폰(101/102/103)을 고른다. 각 로비폰의 "네트워크 차단"은 따로 동작한다.
가상 로비폰이 필요 없으면 `python3 run.py --one-lobby`. 동 목록·층수는 `common/complex.py`.

**3D 현황** (관리사무소 시연 `/present/office`): 3개 동과 관리사무소를 Three.js로 그린다. 문 열림·거부·입장한 세대·로비폰 연결 상태가
1초마다 실시간으로 반영된다. Three.js는 인터넷 없이 돌도록 `apt_server/static/vendor/`에 넣어 두었다 (`tools/README.md`).

로비폰 화면 위쪽 **네트워크 차단** 버튼을 누르면 로비폰이 서버와 끊긴 것처럼 동작한다 (오프라인 시연).

### 시연 당일 기기 배치

| 기기 | 역할 |
|---|---|
| Pi + 모니터 + 카메라 | 101동 로비폰 (실제 기기) |
| iPad | 발표자 `/present`: 참여 QR로 폰을 연결하고 자유 시연·상황별 시연 화면으로 |
| 폰 1 | 입주민: 방문자 초대 만들기 |
| 폰 2 | 방문자 ⇄ 택배기사 (화면 위 "택배기사로 ⇄"·"방문자로 ⇄"로 바로 전환) |

### 시연 당일 (Pi 단독, 핫스팟)

Pi에 모니터(HDMI)·카메라를 연결하고, Pi 화면의 터미널에서:
```
cd ~/embedded-os && source .venv/bin/activate   # venv를 쓰는 경우
python3 run.py --camera --kiosk --hotspot
```
- Pi가 와이파이 `DEADLOCK-DEMO` (비밀번호 `deadlock1234`)를 만든다. 바꾸려면 `--ssid 이름 --wifi-password 비번`.
- 터미널에 **와이파이 QR**과 **역할 선택 QR**(`https://10.42.0.1:5000`)이 찍힌다.
  모든 폰·노트북이 두 QR을 차례로 찍고 → 입주민 / 방문자 / 택배기사 / 관리사무소 중 하나를 고른다.
- 모니터에는 로비폰 화면이 전체 화면으로 뜬다.
- 핫스팟을 켜면 와이파이로 연결한 Connect·SSH는 끊긴다 → 반드시 **Pi 모니터+키보드**에서 실행.
- 끝나면 `sudo nmcli connection down Hotspot` (집 와이파이로 돌아감).
- 핫스팟이 안 켜지면 `sudo raspi-config` → Localisation → WLAN Country → KR.

**프로그램을 따로 켜고 싶을 때** (디버깅용)
```
python3 -m apt_server.app                         # 단지 서버
python3 -m lobby.main --input stdin --no-gpio     # 로비폰: QR 문자열 붙여 넣기
python3 -m courier_server.issue --dong 101 --ho 1203   # 택배 QR 발급
python3 -m unittest -v                            # 자동 테스트
```

## 3. 시험해 볼 시나리오

**테스트 패널 버튼** (택배 6가지, 방문자 5가지): 정상 → 허용, 같은 QR 다시 → 이미 사용됨,
다른 동 · 배송 시간 지남 · 위조 · 미등록 택배사 → 거부, 캡처한 방문자 QR(90초 전) → 만료,
링크를 다른 폰에서 사용 → 다른 기기, 방문 시간 전 → 거부.

**택배 QR 폐기**: 관리사무소 화면에서 운송장번호로 "배송 취소" 후 그 QR → 폐기된 택배 QR

**방문자 QR**
1. 입주민 화면(`/home`)에서 "초대 링크 만들기" → 나온 QR을 방문자 폰 카메라로 찍어 링크 열기
2. 방문자 폰에 30초마다 바뀌는 QR이 뜬다 ("테스트용 QR 문자열"을 펼치면 문자열 복사 가능)
3. 그 문자열을 테스트 패널의 "직접 보내기"에 붙여 넣기(또는 카메라로 비추기) → 허용, 다시 → 이미 사용된 초대
4. 같은 링크를 다른 폰에서 열기 → "이미 다른 기기에서 열렸어요"
5. QR을 캡처해 두었다가 1분 뒤 사용 → 만료된 QR (캡처 의심)
6. 입주민 화면에서 초대 **취소** → 그 방문자 QR → 취소된 방문 초대

**오프라인 검증**
1. 로비폰 화면의 **네트워크 차단** 버튼을 누른다 (또는 단지 서버 터미널에서 Ctrl+C)
2. 택배 QR → 허용 (오프라인), 방문자 QR → 서버 연결 안 됨
3. 버튼을 다시 누르거나 서버를 다시 실행 → 몇 초 안에 오프라인 기록이 서버로 동기화되어 관리 화면에 표시
4. 오프라인 동안 같은 택배 QR이 다른 곳에서 쓰였다면 "중복 사용 경고"

## 핀 (BCM, 보고서 2.1과 동일)

릴레이 27 · 신호등 초록/노랑/빨강 22/23/24 · 부저 5 · PIR 17.
GPIO 18~21은 Fusion HAT+ 오디오와 겹치므로 쓰지 않는다. 핀을 바꾸면 `lobby/config.py`만 고친다.

## 데이터

- `lobby/data/lobby.db`: 로비폰 출입 기록, 사용한 토큰, 동기화 대기
- `apt_server/data/apt.db`: 초대, 택배 상태, 전체 출입 기록
- 처음부터 다시 시험하려면 두 `data` 폴더를 지운다.
