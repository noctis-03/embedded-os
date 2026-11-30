# 비밀번호 없는 공동현관 출입 시스템 (팀 데드락)

라즈베리파이 한 대에서 세 역할을 별도 프로그램으로 실행한다. 실제 구조에서는 각각 다른 장비라고 가정하고, 서로 HTTP로만 통신한다.

| 폴더 | 역할 | 실제 구조 |
|---|---|---|
| `lobby/` | 로비폰: QR 인식·검증, 문 제어, 로비폰 화면(웹), 오프라인 기록·동기화 | 공동현관 단말 |
| `apt_server/` | 단지 서버: 방문자 초대·기기 등록, 토큰 상태, 출입 기록 화면 | 관리사무소 서버 |
| `courier_server/` | 택배사 서버: 택배 QR 서명·발급 (개인키 보관) | 택배회사 서버 |
| `common/` | QR 토큰 형식·서명·검증 공통 코드 | — |

로비폰은 택배사 **공개키만** 읽는다. 택배사 개인키(`courier_server/keys/`)는 로비폰 코드에서 열지 않는다.

## 1. 설치 (Pi에서 한 번)

```
sudo apt install -y python3-cryptography python3-qrcode python3-pil python3-opencv \
    python3-picamera2 python3-gpiozero python3-flask python3-requests libzbar0t64 fonts-noto-cjk
pip install --break-system-packages pyzbar
```

`fonts-noto-cjk`는 로비폰 화면의 한글 글꼴이다 (인터넷 없이도 한글이 보이게).

모든 명령은 이 폴더(`qr-entry`) 안에서 실행한다.

```
python3 -m unittest -v                 # 자동 테스트 27개 통과 확인
python3 -m courier_server.keygen CJ    # 택배사 키 (한 번만)
bash apt_server/make_cert.sh           # 단지 서버 HTTPS 인증서 (한 번만, IP가 바뀌면 다시)
```

## 2. 실행 (터미널 2개)

**터미널 1: 단지 서버**
```
python3 -m apt_server.app
```
PC·폰 브라우저에서 `https://ai-fusion.local:5000` (또는 `https://<Pi IP>:5000`)을 연다.
자체 서명 인증서라 처음에 보안 경고가 나오면 "고급 → 계속 진행"을 누른다.

**터미널 2: 로비폰**
```
python3 -m lobby.main --input stdin --no-gpio   # 카메라·부품 없이: QR 문자열 붙여 넣기
python3 -m lobby.main --no-gpio                 # 카메라로 읽기, 결과는 화면에만
python3 -m lobby.main                           # 카메라 + 릴레이·신호등·부저
```

**로비폰 화면**

로비폰을 실행하면 화면(웹)도 함께 켜진다.
- Pi 모니터: `chromium --kiosk http://localhost:8000` (전체 화면, 끄기는 Alt+F4)
- 노트북·폰 (시연용): `http://ai-fusion.local:8000` 또는 `http://<Pi IP>:8000`
- WSL에서 개발할 때: 윈도우 브라우저로 `http://localhost:8000`

화면 상태: 대기 → 확인 중 → 허용(초록) 또는 거부(빨강, 이유 표시) → 대기.
위쪽 **네트워크 차단** 버튼을 누르면 로비폰이 서버와 끊긴 것처럼 동작한다 (오프라인 시연).
화면 없이 실행하려면 `--no-web`.

## 3. 시험해 볼 시나리오

**택배 QR**
```
python3 -m courier_server.issue --dong 101 --ho 1203
```
- 출력된 문자열을 로비폰에 붙여 넣기 → 허용 (온라인)
- 같은 문자열 다시 → 이미 사용된 QR
- `python3 -m lobby.verify_cli courier_server/out/<운송장>.txt --tamper` → 서명 불일치 (위조)
- 관리 화면에서 운송장번호로 "배송 취소" 후 그 QR → 폐기된 택배 QR
- `--dong 102`로 발급 → 다른 동 택배

**방문자 QR**
1. 관리 화면에서 "링크 발급" → 나온 QR을 방문자 폰 카메라로 찍어 링크 열기
2. 방문자 폰에 30초마다 바뀌는 QR이 뜬다 ("테스트용 QR 문자열"을 펼치면 문자열 복사 가능)
3. 그 문자열을 로비폰에 붙여 넣기(또는 카메라로 비추기) → 허용, 다시 → 이미 사용된 초대
4. 같은 링크를 다른 폰에서 열기 → "이미 다른 기기에서 열렸어요"
5. QR을 캡처해 두었다가 1분 뒤 사용 → 만료된 QR (캡처 의심)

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
