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
import signal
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


def keep_screen_on() -> list[str]:
    """Pi 모니터가 시연 중에 꺼지지 않게 화면 보호기·화면 끄기 타이머를 끈다.
    이번 로그인 동안만 적용되고, Pi를 다시 켜면 원래 설정으로 돌아간다."""
    done = []
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    if shutil.which("xset"):                       # X11 (예전 Raspberry Pi OS)
        ok = all(subprocess.run(["xset", *a], env=env, capture_output=True).returncode == 0
                 for a in (["s", "off"], ["s", "noblank"], ["-dpms"]))
        if ok:
            done.append("화면 보호기(X11)")
    if shutil.which("pkill"):                      # Wayland (Bookworm): swayidle이 화면을 끈다
        if subprocess.run(["pkill", "-x", "swayidle"], capture_output=True).returncode == 0:
            done.append("화면 끄기 타이머(swayidle)")
    return done


def open_kiosk(url: str):
    """전체 화면 브라우저를 연다. 끌 때 닫을 수 있게 프로세스를 돌려준다."""
    for exe in ("chromium", "chromium-browser"):
        if shutil.which(exe):
            # 시연 준비 화면이 Pi 자신의 https(자체 인증서)라서 인증서 경고를 건너뛴다 (Pi 모니터 전용)
            # --password-store=basic: 자동 로그인일 때 뜨는 '키링 잠금 해제' 비밀번호 창을 막는다
            return subprocess.Popen([exe, "--kiosk", "--noerrdialogs", "--disable-infobars", "--password-store=basic",
                              "--incognito", "--ignore-certificate-errors", "--test-type", url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    open_browser(url)
    return None


def start_hotspot(ssid: str, password: str) -> str | None:
    """Pi의 와이파이를 핫스팟으로 바꾼다. 성공하면 Pi 주소(보통 10.42.0.1)를 돌려준다."""
    from apt_server.certs import HOTSPOT_IP, local_ips
    if not shutil.which("nmcli"):
        print("nmcli가 없어서 핫스팟을 켤 수 없어요 (Pi에서만 됩니다)")
        return None
    print(f"핫스팟 켜는 중… (와이파이로 연결한 SSH·Connect는 끊겨요)")
    cmd = ["nmcli", "device", "wifi", "hotspot", "ifname", "wlan0",
           "con-name", "Hotspot", "ssid", ssid, "password", password]
    # 바탕화면 사용자는 보통 sudo 없이 된다. 안 되면 비밀번호를 묻지 않는 sudo(-n)로 (메뉴에는 칠 곳이 없어서)
    for attempt in (cmd, ["sudo", "-n"] + cmd):
        result = subprocess.run(attempt, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if result.returncode == 0:
            break
    if result.returncode != 0:
        error = (result.stderr or result.stdout).strip()
        print("핫스팟을 켜지 못했어요:", error)
        if "password" in error or "authoriz" in error.lower() or "권한" in error:
            print("  → 한 번만 터미널에서: bash tools/make_desktop_shortcut.sh (비밀번호 없이 핫스팟을 켜게 설정)")
        else:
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


def _stop_on_term(signum, frame):
    raise KeyboardInterrupt      # 메뉴의 '시연 끄기'(SIGTERM)도 Ctrl+C처럼 하위 서버를 정리하고 끈다


def main() -> None:
    signal.signal(signal.SIGTERM, _stop_on_term)
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    parser = argparse.ArgumentParser(description="QR 출입 시스템 한 번에 실행")
    parser.add_argument("--camera", action="store_true", help="카메라로 QR 읽기 (Pi)")
    parser.add_argument("--no-gpio", action="store_true", help="--camera 와 함께: 부품 없이")
    parser.add_argument("--kiosk", action="store_true", help="로비폰 화면을 전체 화면으로 열기 (Pi)")
    parser.add_argument("--no-browser", action="store_true", help="브라우저 자동으로 열지 않기")
    parser.add_argument("--no-panel", action="store_true", help="테스트 패널 끄기")
    parser.add_argument("--one-lobby", action="store_true", help="102·103동 가상 로비폰 끄기")
    parser.add_argument("--hotspot", action="store_true", help="Pi가 와이파이(핫스팟)를 직접 만든다 (시연용)")
    parser.add_argument("--ssid", default="DEADLOCK-DEMO", help="핫스팟 이름")
    parser.add_argument("--wifi-password", default="12345678", help="핫스팟 비밀번호 (8자 이상)")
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
    kiosk_procs = []          # 전체 화면 브라우저 (끌 때 같이 닫는다)
    try:
        env = dict(os.environ)
        if pi_ip:                                  # 발표자 화면의 참여 안내에 와이파이 정보 표시
            env["DEMO_WIFI"] = f"{args.ssid}\n{args.wifi_password}"
        procs.append(subprocess.Popen([sys.executable, "-m", "apt_server.app"], env=env))
        if not wait_until_up("https://127.0.0.1:5000/api/health"):
            sys.exit("단지 서버가 켜지지 않았어요. 위의 오류를 확인하세요 (포트 5000 사용 중?)")

        procs.append(subprocess.Popen([sys.executable, "-m", "courier_server.web"]))
        if not wait_until_up("http://127.0.0.1:7000/api/health"):
            sys.exit("택배사 서버가 켜지지 않았어요. 위의 오류를 확인하세요 (포트 7000 사용 중?)")

        from common.complex import DONGS, LOBBY_PORTS, REAL_DONG
        lobby_cmd = [sys.executable, "-m", "lobby.main", "--dong", REAL_DONG]
        if args.camera:
            lobby_cmd += ["--input", "camera", "--sim-scan"] + (["--no-gpio"] if args.no_gpio else [])
        else:
            lobby_cmd += ["--input", "web", "--no-gpio"]
        procs.append(subprocess.Popen(lobby_cmd))
        if not args.one_lobby:                     # 102·103동 가상 로비폰 (카메라·부품 없음)
            for dong in DONGS:
                if dong != REAL_DONG:
                    procs.append(subprocess.Popen([sys.executable, "-m", "lobby.main", "--dong", dong,
                                                   "--input", "web", "--no-gpio"],
                                                  stdout=subprocess.DEVNULL))
        from common.complex import HOME_PORT
        home_cmd = [sys.executable, "-m", "home.main"] + (["--gpio"] if args.camera and not args.no_gpio else [])
        procs.append(subprocess.Popen(home_cmd))      # 세대 모듈: 실내 택배 배달 서비스 (도어락·센서·판정)
        lobby_url = f"http://localhost:{LOBBY_PORTS[REAL_DONG]}"
        for dong in ([REAL_DONG] if args.one_lobby else DONGS):
            if not wait_until_up(f"http://127.0.0.1:{LOBBY_PORTS[dong]}/api/state"):
                sys.exit(f"{dong}동 로비폰이 켜지지 않았어요. 위의 오류를 확인하세요 "
                         f"(포트 {LOBBY_PORTS[dong]} 사용 중?)")

        if not wait_until_up(f"http://127.0.0.1:{HOME_PORT}/api/state"):
            print(f"세대 모듈이 켜지지 않았어요 (포트 {HOME_PORT}). 실내 택배 배달 서비스 시연만 빼고 계속해요")
        if not args.no_panel:
            from devtools import panel
            panel.start(8100)
            wait_until_up("http://127.0.0.1:8100/")

        from apt_server.certs import preferred_ip
        host = pi_ip or (None if is_wsl() else preferred_ip()) or "localhost"
        hub_url = f"https://{host}:5000"
        print("\n" + "=" * 60)
        print(" QR 출입 시스템 실행 중  (끄기: Ctrl+C)")
        print(f"  모든 기기 → {hub_url}   (들어가서 역할 선택)")
        print("     입주민 · 방문자 · 택배기사 · 로비폰 · 관리사무소(3D 현황) · 테스트 패널")
        print("  로비폰: 101동 실제 기기" + ("" if args.one_lobby else " + 102·103동 가상 (포트 8001·8002)"))
        print(f"  세대 모듈(실내 택배 배달 서비스): 101동 1203호 · 포트 {HOME_PORT}" + (" · 부품 사용" if args.camera and not args.no_gpio else " · 부품 없음"))
        print(f"  시연 준비      → https://localhost:5000/setup  (Pi 모니터: iPad로 발표자 QR 찍기)")
        print(f"  발표자(iPad)  → {hub_url}/present")
        print(f"  이 컴퓨터에서는 https://localhost:5000")
        print("  처음 접속 시 '안전하지 않음' 경고 → 고급 → 계속 (시연용 인증서)")
        if pi_ip:
            print("-" * 60)
            print(f"  와이파이  {args.ssid}   비밀번호  {args.wifi_password}")
            print("  핫스팟 끄기: nmcli connection down Hotspot  (안 되면 앞에 sudo)")
            print("=" * 60)
            print("\n[1] 폰 카메라로 찍으면 와이파이 연결")
            print_qr(f"WIFI:T:WPA;S:{args.ssid};P:{args.wifi_password};;")
            print("[2] 연결 후 찍으면 역할 선택 화면")
            print_qr(hub_url)
        else:
            print("=" * 60 + "\n")

        if args.kiosk:
            off = keep_screen_on()
            print("Pi 화면 꺼짐 끔: " + ", ".join(off) if off else
                  "Pi 화면 꺼짐을 끄지 못했어요 → sudo raspi-config → Display Options → Screen Blanking → No")
            kiosk = open_kiosk("https://localhost:5000/setup")   # 발표자 지정 후 로비폰 화면으로 바뀐다
            if kiosk:
                kiosk_procs.append(kiosk)
        elif not args.no_browser:
            open_browser("https://localhost:5000/setup")     # 처음에는 시연 준비 화면

        while all(p.poll() is None for p in procs):
            time.sleep(1)
        print("프로그램 하나가 멈췄어요. 위의 오류를 확인하세요.")
    except KeyboardInterrupt:
        print("\n끄는 중…")
    finally:
        for p in kiosk_procs + procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
