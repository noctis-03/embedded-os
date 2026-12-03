"""로비폰 → 단지 서버 통신. 서버가 꺼져 있거나 응답이 없으면 ServerDown."""
import requests
import urllib3

# 시연용 자체 서명 인증서라 인증서 검증 경고를 끈다 (실제 환경에서는 정식 인증서 사용).
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class ServerDown(Exception):
    pass


class AptClient:
    # 모든 인스턴스(판정·동기화 스레드)가 함께 쓰는 값
    blocked = False      # 시연용 '네트워크 차단' 스위치
    on_status = None     # 연결 상태가 바뀔 때 부를 함수 (True=온라인)

    def __init__(self, base_url, lobby_id: str, lobby_dong: str, timeout: float = 1.5,
                 virtual: bool = False):
        self.base_url = (base_url or "").rstrip("/")
        self.lobby_id = lobby_id
        self.lobby_dong = lobby_dong
        self.timeout = timeout
        # 서버가 '어느 동 로비폰이 살아 있는지' 알 수 있게 모든 요청에 붙인다
        self.headers = {"X-Device": "lobby", "X-Lobby-Dong": str(lobby_dong),
                        "X-Lobby-Kind": "virtual" if virtual else "real"}

    @classmethod
    def _report(cls, online: bool) -> None:
        if cls.on_status:
            cls.on_status(online)

    def _request(self, method: str, path: str, data: dict | None = None) -> dict:
        if AptClient.blocked:
            self._report(False)
            raise ServerDown("네트워크 차단 (시연)")
        if not self.base_url:
            self._report(False)
            raise ServerDown("서버 주소 없음")
        try:
            response = requests.request(method, self.base_url + path, json=data,
                                        timeout=self.timeout, verify=False,
                                        headers=self.headers)
        except requests.RequestException as error:
            self._report(False)
            raise ServerDown(str(error))
        if response.status_code >= 500:
            self._report(False)
            raise ServerDown(f"서버 오류 {response.status_code}")
        self._report(True)
        return response.json()

    def _post(self, path: str, data: dict) -> dict:
        return self._request("POST", path, data)

    def health(self) -> bool:
        try:
            return bool(self._request("GET", "/api/health").get("ok"))
        except ServerDown:
            return False

    def verify_visitor(self, token: str) -> dict:
        return self._post("/api/visitor/verify", {
            "token": token, "lobby_id": self.lobby_id, "lobby_dong": self.lobby_dong})

    def use_parcel(self, key: str) -> dict:
        return self._post("/api/parcel/use", {"key": key, "lobby_id": self.lobby_id})

    def report_reuse(self, key: str) -> dict:
        return self._post("/api/parcel/reuse", {"key": key, "lobby_id": self.lobby_id})

    def sync_parcels(self, items: list) -> dict:
        return self._post("/api/parcel/sync", {"items": items})

    def log(self, kind: str, allowed: bool, reason: str, detail: str = "", ts: str = "") -> None:
        self._post("/api/log", {"lobby_id": self.lobby_id, "kind": kind, "ts": ts,
                                "allowed": allowed, "reason": reason, "detail": detail})
