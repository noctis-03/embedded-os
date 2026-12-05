"""시연 끄기: 로비폰 화면 구석 길게 누르기(A)와 실물 버튼(D)이 함께 쓴다.

run.py가 띄운 프로그램이면 부모(run.py)에 SIGTERM → run.py가 Ctrl+C처럼 서버·전체 화면 브라우저를 정리하고 끈다.
혼자 켠 로비폰(python3 -m lobby.main)이면 자기 자신만 끈다.
"""
import os
import signal
from pathlib import Path


def parent_is_run_py(ppid: int) -> bool:
    try:
        cmdline = Path(f"/proc/{ppid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return any(part.endswith(b"run.py") for part in cmdline)


def stop_demo() -> str:
    ppid = os.getppid()
    if parent_is_run_py(ppid):
        os.kill(ppid, signal.SIGTERM)
        return "run.py"
    os.kill(os.getpid(), signal.SIGINT)
    return "self"
