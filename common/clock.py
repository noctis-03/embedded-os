"""시연 시계. 모든 프로그램(단지 서버·로비폰·택배사 서버)이 이 시계를 쓴다.

발표자 화면의 '설정'에서 시각을 맞추면, 그 시각부터 실제 시간과 같은 속도로 흘러간다.
(실제 시각과의 차이(offset)만 data/demo_clock.json 에 저장하고, 프로그램들이 그 파일을 읽는다.)
파일이 없으면 실제 시간 그대로.
"""
import datetime as dt
import json
import os
import time as _time
from pathlib import Path

FILE = Path(os.environ.get("DEMO_CLOCK_FILE") or Path(__file__).resolve().parent.parent / "data" / "demo_clock.json")
_cache = {"path": None, "mtime": None, "offset": 0.0}


def offset() -> float:
    """시연 시각 - 실제 시각 (초)."""
    path = Path(FILE)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return 0.0
    if (_cache["path"], _cache["mtime"]) != (str(path), mtime):
        try:
            value = float(json.loads(path.read_text())["offset"])
        except (OSError, ValueError, KeyError, TypeError):
            value = 0.0
        _cache.update(path=str(path), mtime=mtime, offset=value)
    return _cache["offset"]


def time() -> float:
    return _time.time() + offset()


def now() -> dt.datetime:
    return dt.datetime.fromtimestamp(time())


def today() -> dt.date:
    return now().date()


def is_set() -> bool:
    return offset() != 0.0


def set_to(target: dt.datetime) -> None:
    path = Path(FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"offset": target.timestamp() - _time.time(),
                               "set_to": target.isoformat(timespec="seconds")}))
    os.replace(tmp, path)


def reset() -> None:
    """실제 시간으로."""
    try:
        Path(FILE).unlink()
    except FileNotFoundError:
        pass
