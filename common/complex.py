"""단지 구성. 3D 현황·로비폰·테스트 패널이 함께 쓴다.

시연에서는 101동 로비폰만 실제 기기(Pi + 카메라 + 문 릴레이)이고,
102·103동은 같은 Pi에서 도는 '가상 로비폰'(카메라 없이 웹으로 QR을 받는 같은 프로그램)이다.
"""
DONGS = ["101", "102", "103"]
REAL_DONG = "101"
FLOORS = 15
UNITS_PER_FLOOR = 4                       # 호수 끝자리 01~04

# 동별 로비폰 화면(웹) 포트
LOBBY_PORTS = {"101": 8000, "102": 8001, "103": 8002}


def lobby_name(dong: str) -> str:
    return f"{dong}동 공동현관" + ("" if dong == REAL_DONG else " (가상)")


def unit_position(ho: str) -> tuple[int, int] | None:
    """'1203' → (12층, 3번째 호). 범위를 벗어나면 None."""
    if not ho.isdigit() or len(ho) < 3:
        return None
    floor, unit = int(ho[:-2]), int(ho[-2:])
    if 1 <= floor <= FLOORS and 1 <= unit <= UNITS_PER_FLOOR:
        return floor, unit
    return None

# 실내 택배 배달 서비스(현관 한정 실내 배송) 시연 세대: 실제 모형 문·센서가 붙는 집
HOME_DONG = REAL_DONG
HOME_HO = "1203"
HOME_PORT = 8200                          # 세대 모듈(도어락·센서·판정) 웹 포트
