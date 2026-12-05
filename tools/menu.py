"""Pi 바탕화면 '데드락 메뉴': 자주 쓰는 명령을 버튼으로. 키보드 없이 마우스·터치로 쓴다.

    python3 tools/menu.py          (바탕화면 아이콘: bash tools/make_desktop_shortcut.sh)

아래 창에 명령의 출력이 나온다. 시연은 따로 돌고, '시연 끄기'로 끈다.
"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

# (구역, [(버튼 이름, 명령, 확인 문구 또는 None)])
DEMO = "demo"
SECTIONS = [
    ("시연", [
        ("▶ 시연 시작\n(핫스팟)", [PY, "run.py", "--camera", "--kiosk", "--hotspot"], DEMO),
        ("▶ 시연 시작\n(지금 와이파이)", [PY, "run.py", "--camera", "--kiosk"], DEMO),
        ("■ 시연 끄기", "stop", None),
        ("핫스팟 끄기", ["bash", "-c", "nmcli connection down Hotspot || sudo -n nmcli connection down Hotspot"], None),
    ]),
    ("부품 (시연을 끈 뒤)", [
        ("신호등", [PY, "-m", "lobby.quick_test", "lights"], None),
        ("소리", [PY, "-m", "lobby.quick_test", "sound"], None),
        ("문 열고 닫기", [PY, "-m", "lobby.quick_test", "door"], None),
        ("문 닫기\n(위치 맞추기)", [PY, "-m", "lobby.quick_test", "door_close"], None),
        ("OLED", [PY, "-m", "lobby.quick_test", "oled"], None),
        ("PIR 10초", [PY, "-m", "lobby.quick_test", "pir"], None),
        ("끄기 버튼 10초", [PY, "-m", "lobby.quick_test", "button"], None),
    ]),
    ("상태", [
        ("온도 · 전원", ["bash", "-c", "vcgencmd measure_temp; vcgencmd get_throttled; "
                                     "echo '(throttled=0x0 이면 정상, 70도 아래면 괜찮음)'"], None),
        ("Pi 주소", ["bash", "-c", "hostname -I; hostname"], None),
        ("I²C 찾기\n(OLED 3c)", ["i2cdetect", "-y", "1"], None),
        ("최신으로\n받기", ["git", "pull", "--ff-only"], None),
    ]),
    ("Pi", [
        ("다시 시작", ["bash", "-c", "systemctl reboot || sudo -n reboot"], "Pi를 다시 시작할까요?"),
        ("전원 끄기", ["bash", "-c", "systemctl poweroff || sudo -n poweroff"], "Pi를 끌까요? 다시 켜려면 전원선을 뽑았다 꽂아야 해요."),
    ]),
]

# 패턴의 [r] 같은 괄호: 이 bash 명령줄 자신은 걸리지 않게 하는 요령
STOP_DEMO = ["bash", "-c",
             "pkill -TERM -f '[r]un.py'; sleep 3; "
             "pkill -f '[-]-kiosk'; "
             "pkill -f '[-]m (apt_server[.]app|courier_server[.]web|lobby[.]main|home[.]main)'; "
             "pkill -9 -f '[r]un.py'; echo '시연을 껐어요'"]


class Menu:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.lines = queue.Queue()
        self.demo = None
        root.title("데드락 메뉴")
        root.configure(bg="#f4f4f2")
        width, height = min(960, root.winfo_screenwidth()), min(760, root.winfo_screenheight() - 60)
        root.geometry(f"{width}x{height}+0+0")
        font = ("Noto Sans CJK KR", 13)
        top = tk.Frame(root, bg="#f4f4f2")
        top.pack(fill="x", padx=10, pady=(10, 0))
        for title, buttons in SECTIONS:
            box = tk.LabelFrame(top, text=title, bg="#f4f4f2", font=(font[0], 12, "bold"), padx=6, pady=6)
            box.pack(fill="x", pady=4)
            for i, (label, cmd, confirm) in enumerate(buttons):
                color = "#d6ecd2" if confirm == DEMO else "#f6d5d5" if cmd == "stop" else "white"
                b = tk.Button(box, text=label, font=font, bg=color, width=12, height=2, relief="groove",
                              command=lambda l=label, c=cmd, k=confirm: self.press(l, c, k))
                b.grid(row=i // 4, column=i % 4, padx=4, pady=2, sticky="nsew")
            for col in range(4):
                box.columnconfigure(col, weight=1)
        bottom = tk.Frame(root, bg="#f4f4f2")
        bottom.pack(fill="both", expand=True, padx=10, pady=10)
        self.status = tk.Label(bottom, text="시연: 꺼짐", anchor="w", bg="#f4f4f2", font=font)
        self.status.pack(fill="x")
        self.out = tk.Text(bottom, height=10, font=("DejaVu Sans Mono", 10), bg="#1e1e1e", fg="#e6e6e6",
                           wrap="char")
        self.out.pack(fill="both", expand=True)
        tk.Button(bottom, text="출력 지우기", command=lambda: self.out.delete("1.0", "end")).pack(anchor="e", pady=(4, 0))
        self.outside_demo = False      # 메뉴 밖(아이콘·터미널)에서 켠 시연도 '켜짐'으로
        self.root.after(100, self.pump)
        self.root.after(500, self.check_outside)

    def log(self, text: str) -> None:
        self.lines.put(text)

    def pump(self) -> None:
        while not self.lines.empty():
            self.out.insert("end", self.lines.get())
            self.out.see("end")
        running = (self.demo is not None and self.demo.poll() is None) or self.outside_demo
        self.status.config(text="시연: 켜짐 ●" if running else "시연: 꺼짐",
                           fg="#1d7a35" if running else "#555")
        self.root.after(150, self.pump)

    def check_outside(self) -> None:
        def look():
            try:
                out = subprocess.run(["pgrep", "-f", "[r]un.py"], capture_output=True, text=True).stdout
                self.outside_demo = bool(out.strip())
            except FileNotFoundError:
                pass
        threading.Thread(target=look, daemon=True).start()
        self.root.after(2000, self.check_outside)

    def press(self, label: str, cmd, confirm) -> None:
        name = label.replace("\n", " ")
        if confirm and confirm != DEMO and not messagebox.askyesno("확인", confirm):
            return
        if cmd == "stop":
            cmd = STOP_DEMO
        if confirm == DEMO:
            if (self.demo is not None and self.demo.poll() is None) or self.outside_demo:
                messagebox.showinfo("시연", "시연이 이미 켜져 있어요. 다시 하려면 먼저 '시연 끄기'.")
                return
            self.demo = self.run(name, cmd)
        else:
            self.run(name, cmd)

    def run(self, name: str, cmd):
        self.log(f"\n$ {name}\n")
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        try:
            proc = subprocess.Popen(cmd, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, text=True, env=env, bufsize=1)
        except FileNotFoundError as error:
            self.log(f"없는 명령이에요: {error.filename}\n")
            return None

        def read():
            for line in proc.stdout:
                self.log(line)
            code = proc.wait()
            self.log("(끝)\n" if code == 0 else f"(끝, 오류 {code})\n")

        threading.Thread(target=read, daemon=True).start()
        return proc


def main() -> None:
    root = tk.Tk()
    Menu(root)
    root.mainloop()


if __name__ == "__main__":
    main()
