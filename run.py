"""한 번에 실행하기.

    python3 run.py              # 개발 컴퓨터(WSL)·Pi: 서버 + 로비폰 + 테스트 패널, 브라우저 자동 열기
    python3 run.py --camera     # Pi: 카메라로 QR 읽기 + 부품(GPIO) 제어 (테스트 패널도 함께)
    python3 run.py --kiosk      # Pi: 로비폰 화면을 전체 화면으로 (시연용)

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


def main() -> None:
    parser = argparse.ArgumentParser(description="QR 출입 시스템 한 번에 실행")
    parser.add_argument("--camera", action="store_true", help="카메라로 QR 읽기 (Pi)")
    parser.add_argument("--no-gpio", action="store_true", help="--camera 와 함께: 부품 없이")
    parser.add_argument("--kiosk", action="store_true", help="로비폰 화면을 전체 화면으로 열기 (Pi)")
    parser.add_argument("--no-browser", action="store_true", help="브라우저 자동으로 열지 않기")
    parser.add_argument("--no-panel", action="store_true", help="테스트 패널 끄기")
    args = parser.parse_args()

    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    check_packages(args.camera)

    from apt_server.certs import ensure_cert
    from courier_server.keygen import ensure as ensure_courier_key
    from lobby import config
    if ensure_courier_key("CJ"):
        print("택배사(CJ) 키를 새로 만들었어요")
    ensure_cert()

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
        print("  관리 화면       https://localhost:5000")
        if not args.no_panel:
            print(f"  테스트 패널     {panel_url}   ← 버튼으로 QR 보내기")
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
