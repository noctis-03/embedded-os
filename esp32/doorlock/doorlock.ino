// 세대 도어락 ESP32 (101동 1203호 모형 현관)
//
// 하는 일: 리드 스위치 2개(현관문·중문)를 읽어 Pi 세대 모듈로 보내고,
//          돌아온 상태대로 서보(도어락)와 부저를 움직인다.
// QR 확인·배송 판정은 Pi(home/)가 한다. 이 보드는 센서를 읽고 모터를 움직이기만 한다.
//
// 통신: 0.2초마다  POST http://<Pi>:8200/api/io  {"door_open":false,"inner_open":false}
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
const char* WIFI_PASSWORD = "deadlock1234";    // run.py --hotspot 기본 비밀번호
const char* PI_HOST       = "10.42.0.1";       // 핫스팟일 때 Pi 주소. 학교 와이파이면 Pi의 IP로 바꾼다
const int   PI_PORT       = 8200;              // 세대 모듈 포트

// ---------- 핀 (ESP32 GPIO) ----------
const int PIN_DOOR_REED  = 25;   // 현관문 리드 스위치 (Keyestudio Reed Switch)
const int PIN_INNER_REED = 26;   // 중문 리드 스위치 (SunFounder Reed Switch Module)
const int PIN_SERVO      = 13;   // 도어락 서보 신호선
const int PIN_BUZZER     = 27;   // 능동 부저 모듈 신호선

// 리드 스위치: 자석이 붙어 문이 닫혔을 때 나오는 값. 화면에서 열림/닫힘이 반대면 HIGH로 바꾼다.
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

void setBuzzer(bool on) {
  digitalWrite(PIN_BUZZER, on ? HIGH : LOW);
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

// 응답 JSON에서 "key":true 인지 본다 (공백 무시). 라이브러리 없이 간단히.
bool jsonTrue(String body, const char* key) {
  body.replace(" ", "");
  return body.indexOf(String("\"") + key + "\":true") >= 0;
}

void poll() {
  bool doorOpen  = digitalRead(PIN_DOOR_REED)  != REED_CLOSED_LEVEL;
  bool innerOpen = digitalRead(PIN_INNER_REED) != REED_CLOSED_LEVEL;

  HTTPClient http;
  http.setConnectTimeout(500);
  http.setTimeout(800);
  String url = String("http://") + PI_HOST + ":" + PI_PORT + "/api/io";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"door_open\":") + (doorOpen ? "true" : "false") +
                ",\"inner_open\":" + (innerOpen ? "true" : "false") + "}";
  int code = http.POST(body);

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
  setBuzzer(false);
  ESP32PWM::allocateTimer(0);
  lockServo.setPeriodHertz(50);
  moveServo(true);                 // 켜지면 잠김
  connectWifi();
}

void loop() {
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
