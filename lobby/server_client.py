"""로비폰 → 단지 서버 통신. 서버가 꺼져 있거나 응답이 없으면 ServerDown."""
import requests
import urllib3

# 시연용 자체 서명 인증서라 인증서 검증 경고를 끈다 (실제 환경에서는 정식 인증서 사용).
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class ServerDown(Exception):
    pass


class AptClient:
    def __init__(self, base_url, lobby_id: str, lobby_dong: str, timeout: float = 1.5):
        self.base_url = (base_url or "").rstrip("/")
        self.lobby_id = lobby_id
        self.lobby_dong = lobby_dong
        self.timeout = timeout

    def _post(self, path: str, data: dict) -> dict:
        if not self.base_url:
            raise ServerDown("서버 주소 없음")
        try:
            response = requests.post(self.base_url + path, json=data,
                                     timeout=self.timeout, verify=False)
        except requests.RequestException as error:
            raise ServerDown(str(error))
        if response.status_code >= 500:
            raise ServerDown(f"서버 오류 {response.status_code}")
        return response.json()

    def verify_visitor(self, token: str) -> dict:
        return self._post("/api/visitor/verify", {
            "token": token, "lobby_id": self.lobby_id, "lobby_dong": self.lobby_dong})

    def use_parcel(self, key: str) -> dict:
        return self._post("/api/parcel/use", {"key": key, "lobby_id": self.lobby_id})

    def sync_parcels(self, items: list) -> dict:
        return self._post("/api/parcel/sync", {"items": items})

    def log(self, kind: str, allowed: bool, reason: str, detail: str = "", ts: str = "") -> None:
        self._post("/api/log", {"lobby_id": self.lobby_id, "kind": kind, "ts": ts,
                                "allowed": allowed, "reason": reason, "detail": detail})
