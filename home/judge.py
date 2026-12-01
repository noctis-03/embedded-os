"""배송 모드 판정기. 하드웨어와 무관한 순수 로직 (테스트 가능).

신원은 토큰이, 행동은 센서가 판단한다.
  - 도어락에서 택배 QR(서명·호수·시간창·1회)이 통과하면 '배송 모드'로 들어간다.
  - 센서는 현관/거실 구역, 인원 수, 현관문·중문 열림, 무게만 본다 (카메라 없음).
  - 이상 행동이 감지되면 그 시각 도어락에 쓰인 토큰(택배사·운송장·기사)이 기록에 묶인다.

센서 값 (Snapshot)
  zone     : "none" 사람 없음 / "entry" 현관 / "living" 거실 쪽
  count    : 감지된 사람 수 (LD2410C는 0/1, LD2450은 최대 3)
  door_open, inner_open : 현관문 / 중문 열림
  weight_g : 무게 매트 (선택, 없으면 0)
"""
from dataclasses import dataclass, field

from home import config


@dataclass
class Snapshot:
    zone: str = "none"
    count: int = 0
    door_open: bool = False
    inner_open: bool = False
    weight_g: float = 0.0
    x_cm: float | None = None        # LD2450이면 좌표 (평면도에 그대로 찍는다)
    y_cm: float | None = None

    def as_dict(self) -> dict:
        return {"zone": self.zone, "count": self.count, "door_open": self.door_open,
                "inner_open": self.inner_open, "weight_g": round(self.weight_g), "x_cm": self.x_cm, "y_cm": self.y_cm}


@dataclass
class Delivery:
    company: str
    invoice: str
    device: str = ""                 # 기사 기기 (토큰을 띄운 폰)
    item: str = ""
    unlocked_at: float = 0.0
    door_opened: bool = False
    entered_at: float | None = None  # 현관에 처음 들어온 시각
    left_at: float | None = None     # 현관이 빈 시각 (나간 뒤)
    placed_g: float = 0.0
    base_weight: float = 0.0
    warned_dwell: bool = False
    warned_open: bool = False
    violation: str = ""
    left_logged: bool = False


@dataclass
class Judge:
    state: str = "away"              # away 외출 · delivering 배송 중 · done 배송 완료 · violation 위반
    delivery: Delivery | None = None
    alarm: bool = False              # 부저
    events: list = field(default_factory=list)

    # ---------- 도어락 ----------
    def unlock(self, delivery: Delivery, snap: Snapshot, now: float) -> list:
        delivery.unlocked_at = now
        delivery.base_weight = snap.weight_g
        self.delivery, self.state, self.alarm = delivery, "delivering", False
        return self._emit(now, "unlock", "ok", f"도어락 QR 통과 · 현관문 열림 ({delivery.company} {delivery.invoice})")

    # ---------- 센서 ----------
    def update(self, snap: Snapshot, now: float) -> list:
        out = []
        d = self.delivery
        if self.state not in ("delivering", "violation") or d is None:
            return out

        if snap.door_open:
            d.door_opened = True

        # 도어락만 열고 아무도 안 들어오면 다시 잠근다
        if self.state == "delivering" and not d.door_opened and now - d.unlocked_at > config.UNLOCK_TIMEOUT_SECONDS:
            out += self._emit(now, "relock", "info", "문을 열지 않아 다시 잠갔어요")
            self.state, self.delivery = "away", None
            return out

        # 위반: 거실 진입 · 중문 열림 · 인원 초과
        if self.state == "delivering":
            why = ("거실 쪽으로 들어왔어요" if snap.zone == "living" else
                   "중문이 열렸어요" if snap.inner_open else
                   f"{snap.count}명이 감지됐어요 (인증은 1명)" if snap.count >= 2 else "")
            if why:
                d.violation = why
                self.state, self.alarm = "violation", True
                out += self._emit(now, "violation", "no", f"위반 · {why}")

        # 현관 체류 시간
        if snap.zone == "entry":
            d.entered_at = d.entered_at or now
            d.left_at = None
            if (self.state == "delivering" and not d.warned_dwell
                    and now - d.entered_at > config.DWELL_WARN_SECONDS):
                d.warned_dwell = True
                out += self._emit(now, "dwell", "warn", f"주의 · 현관에 {config.DWELL_WARN_SECONDS}초 넘게 머물러요")
        elif snap.zone == "none" and d.entered_at and d.left_at is None:
            d.left_at = now

        # 택배 놓임 (무게 매트)
        placed = snap.weight_g - d.base_weight
        if placed >= config.PLACED_MIN_GRAMS and d.placed_g < config.PLACED_MIN_GRAMS:
            d.placed_g = placed
            out += self._emit(now, "placed", "info", f"택배 놓임 · {placed / 1000:.1f}kg")

        # 나갔는데 문이 열려 있음
        if (d.left_at is not None and snap.door_open and not d.warned_open
                and now - d.left_at > config.DOOR_LEFT_OPEN_SECONDS):
            d.warned_open = True
            out += self._emit(now, "door_left_open", "warn", "이상 · 기사가 나갔는데 현관문이 열려 있어요")

        # 배송 완료: 문 닫힘 + 현관 비움 (위반이 있었으면 '나감'으로만 남긴다)
        if d.door_opened and not snap.door_open and snap.zone == "none" and snap.count == 0:
            if self.state == "delivering":
                out += self._emit(now, "done", "ok",
                                  "배송 완료 · 문 닫힘, 현관 비움" + (f" ({d.placed_g / 1000:.1f}kg)" if d.placed_g else ""))
                self.state = "done"
            elif self.state == "violation" and not d.left_logged:
                d.left_logged = True
                out += self._emit(now, "left", "info", "기사가 나가고 문이 닫혔어요 (위반 기록은 남아요)")
        return out

    def alarm_off(self, now: float) -> list:
        if not self.alarm:
            return []
        self.alarm = False
        return self._emit(now, "alarm_off", "info", "부저를 껐어요")

    def reset(self) -> None:
        self.state, self.delivery, self.alarm, self.events = "away", None, False, []

    def _emit(self, now: float, kind: str, level: str, text: str) -> list:
        ev = {"t": now, "kind": kind, "level": level, "text": text,
              "company": self.delivery.company if self.delivery else "",
              "invoice": self.delivery.invoice if self.delivery else ""}
        self.events.append(ev)
        del self.events[:-60]
        return [ev]
