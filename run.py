"""한 번에 실행하기.

    python3 run.py              # 개발 컴퓨터(WSL)·Pi: 서버 + 로비폰 + 테스트 패널, 브라우저 자동 열기
    python3 run.py --camera     # Pi: 카메라로 QR 읽기 + 부품(GPIO) 제어 (테스트 패널도 함께)
    python3 run.py --kiosk      # Pi: 로비폰 화면을 전체 화면으로 (시연용)
    python3 run.py --camera --kiosk --hotspot   # 시연 당일: Pi가 와이파이를 직접 만든다

처음 실행하면 택배사 키와 HTTPS 인증서를 자동으로 만든다. 끄려면 Ctrl+C.
"""
import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGES = {"cryptography": "cryptography", "flask": "flask", "requests": "requests",
            "qrcode": '"qrcode[pil]"', "PIL": "pillow"}


def check_packages(camera: bool) -> None:
    needed = dict(PACKAGES)
    if camera:
        needed.update({"cv2": "opencv-python-headless", "pyzbar": "pyzbar"})
    missing = [pip for module, pip in needed.items() if importlib.util.find_spec(module) is None]
    if missing:
        sys.exit("필요한 패키지가 없어요. 먼저 설치하세요:\n"
                 f"  pip install {' '.join(missing)}\n"
                 "(Pi에서는 README의 apt install 명령을 쓰세요)")


def wait_until_up(url: str, seconds: float = 20) -> bool:
    import requests
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            requests.get(url, timeout=1, verify=False)
            return True
        except requests.RequestException:
            time.sleep(0.3)
    return False


def is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    version = Path("/proc/version")
    return version.exists() and "microsoft" in version.read_text(errors="ignore").lower()


def open_browser(url: str) -> None:
    if is_wsl():                                   # WSL: 윈도우 브라우저로 연다
        subprocess.Popen(["cmd.exe", "/c", "start", "", url],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)


def open_kiosk(url: str) -> None:
    for exe in ("chromium", "chromium-browser"):
        if shutil.which(exe):
            subprocess.Popen([exe, "--kiosk", "--noerrdialogs", "--disable-infobars",
                              "--incognito", url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    open_browser(url)


def start_hotspot(ssid: str, password: str) -> str | None:
    """Pi의 와이파이를 핫스팟으로 바꾼다. 성공하면 Pi 주소(보통 10.42.0.1)를 돌려준다."""
    from apt_server.certs import HOTSPOT_IP, local_ips
    if not shutil.which("nmcli"):
        print("nmcli가 없어서 핫스팟을 켤 수 없어요 (Pi에서만 됩니다)")
        return None
    print(f"핫스팟 켜는 중… (와이파이로 연결한 SSH·Connect는 끊겨요)")
    result = subprocess.run(["sudo", "nmcli", "device", "wifi", "hotspot", "ifname", "wlan0",
                             "con-name", "Hotspot", "ssid", ssid, "password", password],
                            capture_output=True, text=True)
    if result.returncode != 0:
        print("핫스팟을 켜지 못했어요:", (result.stderr or result.stdout).strip())
        print("  → sudo raspi-config 에서 WLAN Country를 KR로 설정했는지 확인하세요")
        return None
    for _ in range(20):                            # 주소가 붙을 때까지 잠깐 기다린다
        if HOTSPOT_IP in local_ips():
            return HOTSPOT_IP
        time.sleep(0.5)
    ips = local_ips()
    return ips[0] if ips else None


def print_qr(text: str) -> None:
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(text)
        qr.print_ascii(invert=True)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="QR 출입 시스템 한 번에 실행")
    parser.add_argument("--camera", action="store_true", help="카메라로 QR 읽기 (Pi)")
    parser.add_argument("--no-gpio", action="store_true", help="--camera 와 함께: 부품 없이")
    parser.add_argument("--kiosk", action="store_true", help="로비폰 화면을 전체 화면으로 열기 (Pi)")
    parser.add_argument("--no-browser", action="store_true", help="브라우저 자동으로 열지 않기")
    parser.add_argument("--no-panel", action="store_true", help="테스트 패널 끄기")
    parser.add_argument("--hotspot", action="store_true", help="Pi가 와이파이(핫스팟)를 직접 만든다 (시연용)")
    parser.add_argument("--ssid", default="DEADLOCK-DEMO", help="핫스팟 이름")
    parser.add_argument("--wifi-password", default="deadlock1234", help="핫스팟 비밀번호 (8자 이상)")
    args = parser.parse_args()
    if args.hotspot and len(args.wifi_password) < 8:
        parser.error("핫스팟 비밀번호는 8자 이상이어야 해요")

    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    check_packages(args.camera)

    from apt_server.certs import ensure_cert
    from courier_server.keygen import ensure as ensure_courier_key
    from lobby import config
    if ensure_courier_key("CJ"):
        print("택배사(CJ) 키를 새로 만들었어요")
    pi_ip = start_hotspot(args.ssid, args.wifi_password) if args.hotspot else None
    ensure_cert()                                  # 핫스팟 주소까지 들어간 인증서

    procs = []
    try:
        procs.append(subprocess.Popen([sys.executable, "-m", "apt_server.app"]))
        if not wait_until_up("https://127.0.0.1:5000/api/health"):
            sys.exit("단지 서버가 켜지지 않았어요. 위의 오류를 확인하세요 (포트 5000 사용 중?)")

        lobby_cmd = [sys.executable, "-m", "lobby.main"]
        if args.camera:
            lobby_cmd += ["--input", "camera", "--sim-scan"] + (["--no-gpio"] if args.no_gpio else [])
        else:
            lobby_cmd += ["--input", "web", "--no-gpio"]
        procs.append(subprocess.Popen(lobby_cmd))
        lobby_url = f"http://localhost:{config.WEB_PORT}"
        if not wait_until_up(f"http://127.0.0.1:{config.WEB_PORT}/api/state"):
            sys.exit("로비폰이 켜지지 않았어요. 위의 오류를 확인하세요 (포트 8000 사용 중?)")

        panel_url = "http://localhost:8100"
        if not args.no_panel:
            from devtools import panel
            panel.start(8100)
            wait_until_up("http://127.0.0.1:8100/")

        print("\n" + "=" * 60)
        print(" QR 출입 시스템 실행 중  (끄기: Ctrl+C)")
        print(f"  로비폰 화면     {lobby_url}")
        print("  입주민 화면     https://localhost:5000/home   ← 방문자 초대 (폰용)")
        print("  관리사무소      https://localhost:5000")
        if not args.no_panel:
            print(f"  테스트 패널     {panel_url}   ← 버튼으로 QR 보내기")
        if pi_ip:
            print("-" * 60)
            print(f"  와이파이  {args.ssid}   비밀번호  {args.wifi_password}")
            print(f"  폰·노트북에서 → 입주민 화면   https://{pi_ip}:5000/home")
            print(f"                  관리사무소    https://{pi_ip}:5000")
            print(f"                  로비폰 화면   http://{pi_ip}:{config.WEB_PORT}")
            if not args.no_panel:
                print(f"                  테스트 패널   http://{pi_ip}:8100")
            print("  (처음 접속 시 '안전하지 않음' 경고 → 고급 → 계속)")
            print("  핫스팟 끄기: sudo nmcli connection down Hotspot")
            print("=" * 60)
            print("\n[1] 폰 카메라로 찍으면 와이파이 연결")
            print_qr(f"WIFI:T:WPA;S:{args.ssid};P:{args.wifi_password};;")
            print(f"[2] 연결 후 찍으면 입주민 화면 (방문자 초대)")
            print_qr(f"https://{pi_ip}:5000/home")
        else:
            print("  다른 기기에서는 localhost 대신 Pi 주소(ai-fusion.local 또는 IP)")
            print("=" * 60 + "\n")

        if args.kiosk:
            open_kiosk(lobby_url)
        elif not args.no_browser:
            open_browser(panel_url if not args.no_panel else lobby_url)

        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("프로그램 하나가 멈췄어요. 위의 오류를 확인하세요.")
    except KeyboardInterrupt:
        print("\n끄는 중…")
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
