# 테스트는 실제 시연 시계 파일(data/demo_clock.json)을 건드리지 않는다
import os
import tempfile

os.environ.setdefault("DEMO_CLOCK_FILE", os.path.join(tempfile.mkdtemp(prefix="clock-"), "demo_clock.json"))
