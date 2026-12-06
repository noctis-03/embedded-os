// 세대 도어락 ESP32 (101동 1203호 모형 현관)
//
// 하는 일: 현관문 홀 센서와 초음파 거리(현관 구역, mmWave 레이더 대체)를 읽어 Pi 세대 모듈로 보내고,
//          돌아온 상태대로 부저(와 서보 도어락, 쓰면)를 움직인다.
// 지금 모형(방향 B): 문은 공동현관과 같은 Pi 모터 문을 함께 쓴다 → USE_SERVO = false.
//                    중문 대신 초음파 거리 기준선으로 '거실 쪽 진입'을 본다 → USE_INNER_REED = false.
// QR 확인·배송 판정은 Pi(home/)가 한다. 이 보드는 센서를 읽고 모터를 움직이기만 한다.
//
// 통신: 0.2초마다  POST http://<Pi>:8200/api/io  {"door_open":false,"inner_open":false,"distance_cm":23.4,"pressure_raw":120}
//       (distance_cm: 초음파가 잰 거리, 반사가 없으면 -1)
//       응답        {"ok":true,"locked":true,"buzzer":false}
// Pi와 연결이 끊기면 잠금 유지 + 부저 끔 (안전 쪽으로).
//
// 준비 (Arduino IDE)
//   1. 보드 매니저: "esp32" (Espressif) 설치 → 보드 "ESP32 Dev Module"
//   2. 라이브러리 매니저: "ESP32Servo" (Kevin Harrington) 설치
//   3. 아래 WIFI_SSID / WIFI_PASSWORD / PI_HOST 를 시연 환경에 맞게 고친다
//   배선은 docs/WIRING.md 의 "세대 도어락 ESP32" 표.

#include <WiFi.h>
#include <HTTPClient.h>
#include <ESP32Servo.h>

// ---------- 네트워크 ----------
const char* WIFI_SSID     = "DEADLOCK-DEMO";   // run.py --hotspot 기본 핫스팟 이름
const char* WIFI_PASSWORD = "12345678";    // run.py --hotspot 기본 비밀번호
const char* PI_HOST       = "10.42.0.1";       // 핫스팟일 때 Pi 주소. 학교 와이파이면 Pi의 IP로 바꾼다
const int   PI_PORT       = 8200;              // 세대 모듈 포트

// ---------- 센서만 시험 (와이파이·Pi 없이) ----------
// true: 와이파이에 붙지 않고 0.5초마다 센서 값을 시리얼 모니터에 찍는다. 켤 때 부저를 0.2초 울린다.
// 배선을 다 끝내고 Pi와 연결할 때 false로 바꿔 다시 업로드한다.
const bool SENSOR_TEST_ONLY = true;

// ---------- 쓰는 부품 (안 단 부품은 false: 빈 핀을 읽어 '열림'으로 오해하지 않게) ----------
const bool USE_DOOR_REED  = true;    // 현관문 홀 센서 (변수 이름은 예전 리드 스위치 그대로)
const bool USE_INNER_REED = false;   // 중문 리드 스위치 (중문이 없으면 false → 늘 '닫힘')
const bool USE_ULTRASONIC = true;    // 초음파 SR01 (현관 구역 거리)
const bool USE_PRESSURE   = true;    // 박막 압력 센서 (현관 바닥 '무게 매트', 택배 놓임)
const bool USE_SERVO      = false;   // 서보 도어락 (방향 B에서는 Pi 모터 문을 쓰므로 false)
// 부저 종류: 밑면에 초록 기판이 보이면 수동 부저(true) → 주파수로 울린다. 까맣게 막혀 있으면 능동 부저(false).
// 수동 부저를 false로 두면 '딸깍' 소리만 난다.
const bool BUZZER_PASSIVE = true;
const int  BUZZER_HZ      = 2700;    // 수동 부저 음 높이 (보통 2~4kHz에서 가장 크다)

// ---------- 핀 (ESP32 GPIO) ----------
const int PIN_DOOR_REED  = 25;   // 현관문 홀 센서 + 자석 (리드 스위치가 닫혀도 '열림'으로 읽혀 교체)
const int PIN_INNER_REED = 26;   // 중문 리드 스위치 (SunFounder Reed Switch Module)
const int PIN_SERVO      = 13;   // 도어락 서보 신호선
const int PIN_BUZZER     = 27;   // 부저 (S8050 트랜지스터 회로)
const int PIN_US_TRIG    = 32;   // 초음파 Trig
const int PIN_US_ECHO    = 33;   // 초음파 Echo (SR01은 3.3V 전원이면 Echo도 3.3V라 바로 연결)
const int PIN_PRESSURE    = 34;   // 박막 압력 센서 (아날로그 입력 전용 핀. 와이파이와 함께 쓰려면 32~39번만)
const unsigned long US_TIMEOUT_US = 25000;     // 이 시간 안에 반사가 없으면 '없음' (약 4m)

// 현관문 홀 센서(·중문 리드 스위치): 자석이 붙어 문이 닫혔을 때 나오는 값. 화면에서 열림/닫힘이 반대면 HIGH로 바꾼다.
const int REED_CLOSED_LEVEL = LOW;

// ---------- 서보 각도 (모형에 달고 맞춘다) ----------
const int SERVO_LOCKED_ANGLE = 0;
const int SERVO_OPEN_ANGLE   = 90;
const unsigned long SERVO_SETTLE_MS = 600;     // 움직인 뒤 이만큼 지나면 신호를 끊어 떨림·전류를 줄인다

const unsigned long POLL_MS = 200;
const int MAX_FAILS = 5;                       // 연속 실패가 이만큼이면 '끊김'으로 보고 잠근다

Servo lockServo;
bool servoLocked = true;
bool servoAttached = false;
bool servoReady = false;        // 처음 한 번은 무조건 움직인다
unsigned long servoMovedAt = 0;
int fails = 0;
unsigned long lastPoll = 0;

void moveServo(bool locked) {
  if (!USE_SERVO) return;
  if (servoReady && locked == servoLocked) return;   // 이미 그 자리면 다시 움직이지 않는다
  servoReady = true;
  if (!servoAttached) {
    lockServo.attach(PIN_SERVO, 500, 2500);
    servoAttached = true;
  }
  lockServo.write(locked ? SERVO_LOCKED_ANGLE : SERVO_OPEN_ANGLE);
  servoLocked = locked;
  servoMovedAt = millis();
  Serial.println(locked ? "[도어락] 잠김" : "[도어락] 열림");
}

bool buzzerOn = false;

void setBuzzer(bool on) {
  if (on == buzzerOn) return;          // 0.2초마다 불려도 소리가 끊기지 않게
  buzzerOn = on;
  if (BUZZER_PASSIVE) {
    if (on) tone(PIN_BUZZER, BUZZER_HZ);
    else { noTone(PIN_BUZZER); digitalWrite(PIN_BUZZER, LOW); }
  } else {
    digitalWrite(PIN_BUZZER, on ? HIGH : LOW);
  }
}

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[와이파이] %s 연결 중", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(250);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n[와이파이] 연결됨 · 내 주소 %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\n[와이파이] 연결 실패 · 다시 시도");
  }
}

// 초음파 거리(cm). 반사가 없으면 -1.
float readDistanceCm() {
  digitalWrite(PIN_US_TRIG, LOW);
  delayMicroseconds(3);
  digitalWrite(PIN_US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_US_TRIG, LOW);
  unsigned long us = pulseIn(PIN_US_ECHO, HIGH, US_TIMEOUT_US);
  if (us == 0) return -1;
  return us * 0.0343 / 2.0;
}

// 박막 압력 센서 값 0~4095 (누를수록 커짐). 4번 읽어 평균.
int readPressure() {
  long sum = 0;
  for (int i = 0; i < 4; i++) sum += analogRead(PIN_PRESSURE);
  return sum / 4;
}

// 응답 JSON에서 "key":true 인지 본다 (공백 무시). 라이브러리 없이 간단히.
bool jsonTrue(String body, const char* key) {
  body.replace(" ", "");
  return body.indexOf(String("\"") + key + "\":true") >= 0;
}

void poll() {
  bool doorOpen  = USE_DOOR_REED  && digitalRead(PIN_DOOR_REED)  != REED_CLOSED_LEVEL;
  bool innerOpen = USE_INNER_REED && digitalRead(PIN_INNER_REED) != REED_CLOSED_LEVEL;
  float distance = USE_ULTRASONIC ? readDistanceCm() : -2;   // -2: 초음파 안 씀
  int pressure = USE_PRESSURE ? readPressure() : -1;

  HTTPClient http;
  http.setConnectTimeout(500);
  http.setTimeout(800);
  String url = String("http://") + PI_HOST + ":" + PI_PORT + "/api/io";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"door_open\":") + (doorOpen ? "true" : "false") +
                ",\"inner_open\":" + (innerOpen ? "true" : "false");
  if (USE_ULTRASONIC) body += String(",\"distance_cm\":") + String(distance, 1);
  if (USE_PRESSURE) body += String(",\"pressure_raw\":") + pressure;
  body += "}";
  int code = http.POST(body);

  static unsigned long lastPrint = 0;
  if (millis() - lastPrint > 1000) {
    lastPrint = millis();
    Serial.printf("[센서] 현관문 %s · 거리 %.1fcm · 압력 %d · Pi 응답 %d\n", doorOpen ? "열림" : "닫힘", distance, pressure, code);
  }

  if (code == 200) {
    String res = http.getString();
    if (fails >= MAX_FAILS) Serial.println("[Pi] 다시 연결됨");
    fails = 0;
    moveServo(jsonTrue(res, "locked"));
    setBuzzer(jsonTrue(res, "buzzer"));
  } else {
    fails++;
    if (fails == MAX_FAILS) {
      Serial.printf("[Pi] 연결 안 됨 (%d) · 잠금 유지, 부저 끔\n", code);
    }
    if (fails >= MAX_FAILS) {
      moveServo(true);
      setBuzzer(false);
    }
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_DOOR_REED, INPUT_PULLUP);
  pinMode(PIN_INNER_REED, INPUT_PULLUP);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
  pinMode(PIN_US_TRIG, OUTPUT);
  pinMode(PIN_US_ECHO, INPUT);
  analogSetPinAttenuation(PIN_PRESSURE, ADC_11db);   // 0~3.3V 전체를 읽는다
  setBuzzer(false);
  if (USE_SERVO) {                 // 서보를 안 쓰면 PWM 타이머를 잡지 않는다 (수동 부저 tone()과 겹치지 않게)
    ESP32PWM::allocateTimer(0);
    lockServo.setPeriodHertz(50);
  }
  moveServo(true);                 // 켜지면 잠김
  if (SENSOR_TEST_ONLY) {
    Serial.println("[시험] 센서만 시험 중 (와이파이 안 씀). 부저 0.2초");
    setBuzzer(true);
    delay(200);
    setBuzzer(false);
    return;
  }
  connectWifi();
}

void sensorTest() {
  static unsigned long last = 0;
  if (millis() - last < 500) return;
  last = millis();
  bool doorOpen  = digitalRead(PIN_DOOR_REED)  != REED_CLOSED_LEVEL;
  bool innerOpen = digitalRead(PIN_INNER_REED) != REED_CLOSED_LEVEL;
  float distance = readDistanceCm();
  int pressure = USE_PRESSURE ? readPressure() : -1;
  Serial.printf("[시험] 현관문 %s · 중문 %s · 거리 %.1fcm · 압력 %d\n",
                USE_DOOR_REED ? (doorOpen ? "열림" : "닫힘") : "안 씀",
                USE_INNER_REED ? (innerOpen ? "열림" : "닫힘") : "안 씀",
                USE_ULTRASONIC ? distance : -2.0f, pressure);
}

void loop() {
  if (SENSOR_TEST_ONLY) {
    sensorTest();
    return;
  }
  if (servoAttached && millis() - servoMovedAt > SERVO_SETTLE_MS) {
    lockServo.detach();
    servoAttached = false;
  }
  if (WiFi.status() != WL_CONNECTED) {
    moveServo(true);
    setBuzzer(false);
    connectWifi();
    return;
  }
  if (millis() - lastPoll >= POLL_MS) {
    lastPoll = millis();
    poll();
  }
}
