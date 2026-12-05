"""로비폰 화면 (웹). 로비폰 프로그램 안에서 함께 실행된다.

    http://localhost:8000        Pi 모니터 (키오스크 모드로 전체 화면)
    http://ai-fusion.local:8000  노트북·폰에서 같은 화면 보기 (시연용)
"""
import json
import logging
import queue
import threading
import time
from pathlib import Path

from common import clock
from flask import Flask, Response, jsonify, render_template, request, send_from_directory

from lobby.server_client import AptClient
from lobby.ui_state import UIState


# 세대 모듈이 같은 모터 문을 열 때 부른다 (방향 B). lobby.main이 하드웨어를 만든 뒤 채운다.
door_opener = None


def create_app(state: UIState, scan_queue: "queue.Queue | None" = None, db_path=None, inbox=None) -> Flask:
    """scan_queue가 있으면 /api/scan 으로 QR 문자열을 받는다 (카메라 대신 테스트 패널에서).
    inbox가 있으면 /api/frame 으로 다른 기기(발표자 iPad)의 카메라 프레임을 받는다."""
    app = Flask(__name__, static_folder=None)          # /static/... 은 아래에서 단지 서버 파일을 직접 내준다
    fonts_dir = Path(__file__).resolve().parent.parent / "apt_server" / "static" / "fonts"

    @app.get("/fonts/<path:name>")
    def fonts(name):
        """단지 서버와 같은 글꼴 (인터넷 없는 핫스팟에서도 보이도록 저장소에 내장)."""
        return send_from_directory(fonts_dir, name, max_age=86400)

    static_dir = Path(__file__).resolve().parent.parent / "apt_server" / "static"

    @app.get("/static/<path:name>")
    def static_files(name):
        """화면 오른쪽 3D(공동현관 근접)에 쓰는 Three.js·장면 코드. 단지 서버와 같은 파일 (인터넷 없이)."""
        if not (name.startswith("vendor/") or name in ("scene3d.js", "home3d.js")):
            return jsonify(ok=False), 404
        return send_from_directory(static_dir, name, max_age=3600)

    @app.get("/api/live")
    def live():
        """3D가 쓰는 단지 현황(세대 창문·로비폰 연결)을 단지 서버에서 받아 넘긴다. 끊겼으면 503."""
        import requests
        from lobby import config
        if AptClient.blocked:
            return jsonify(ok=False), 503
        try:
            res = requests.get(f"{config.APT_SERVER_URL}/api/live", params={"since": request.args.get("since", 0)},
                               timeout=1.5, verify=False)
            return res.content, res.status_code, {"Content-Type": "application/json"}
        except requests.RequestException:
            return jsonify(ok=False), 503

    @app.get("/pi")
    def pi_screen():
        """Pi 모니터 4분할: 로비폰 · 공동현관 근접 3D · 세대 도어락 · 세대 현관 3D를 한 화면에."""
        return render_template("quad.html", lobby=state.data["lobby"])

    @app.get("/door")
    def door():
        """Pi 모니터: 발표자가 실내 배송 시연을 열면 이 화면 (왼쪽 도어락 · 오른쪽 세대 현관 3D)."""
        from common import complex as cx
        return render_template("door.html", home_port=cx.HOME_PORT)

    @app.get("/api/door/state")
    def door_state():
        """세대 모듈(도어락·센서·판정) 상태. 같은 Pi 안이라 네트워크 차단 중에도 보인다."""
        import requests
        from common import complex as cx
        try:
            res = requests.get(f"http://127.0.0.1:{cx.HOME_PORT}/api/state", timeout=1.5)
            return res.content, res.status_code, {"Content-Type": "application/json"}
        except requests.RequestException:
            return jsonify(ok=False), 503

    @app.get("/")
    def kiosk():
        from common import complex as cx
        from lobby import config
        return render_template("kiosk.html", lobby=state.data["lobby"], real=not config.VIRTUAL,
                               dong=config.LOBBY_DONG, complex={"dongs": cx.DONGS, "real": cx.REAL_DONG,
                                                               "floors": cx.FLOORS, "units": cx.UNITS_PER_FLOOR})

    @app.get("/api/presenter")
    def presenter():
        """Pi 모니터의 로비폰 화면이 확인: 발표자가 해제되면 시연 준비 화면(새 발표자 QR)으로 돌아간다."""
        import requests
        from lobby import config
        if AptClient.blocked:
            return jsonify(claimed=True, stage=None)  # 네트워크 차단 시연 중에는 화면을 바꾸지 않음
        try:
            res = requests.get(f"{config.APT_SERVER_URL}/api/presenter", timeout=1.5, verify=False).json()
            # stage: 발표자 iPad가 연 시연 화면. 'inner'(실내 배송)이면 Pi 모니터가 도어락 화면으로 바뀐다
            return jsonify(claimed=bool(res.get("claimed", True)), stage=res.get("stage"))
        except (requests.RequestException, ValueError):
            return jsonify(claimed=True, stage=None)  # 서버가 꺼졌으면 그대로

    @app.get("/api/state")
    def get_state():
        version, data = state.snapshot()
        return jsonify({**data, "version": version})

    @app.get("/events")
    def events():
        """상태가 바뀔 때마다 화면에 보낸다 (Server-Sent Events)."""
        def stream():
            version = -1
            while True:
                version, data = state.wait_change(version, timeout=15)
                data["now"] = clock.time()
                yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
        return Response(stream(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/network")
    def toggle_network():
        """시연용: 로비폰이 단지 서버와 끊긴 것처럼 동작하게 한다."""
        body = request.get_json(silent=True) or {}
        blocked = bool(body.get("blocked", not AptClient.blocked))
        AptClient.blocked = blocked
        state.update(blocked=blocked, online=False if blocked else state.data["online"])
        return jsonify(blocked=blocked)

    @app.post("/api/presence/pause")
    def pause_presence():
        """로비폰 화면 버튼: PIR 자동 꺼짐 멈춤/다시 켜기 (시연·설치 중에 화면을 계속 켜 두기)."""
        body = request.get_json(silent=True) or {}
        paused = bool(body.get("paused", not state.data.get("presence_paused")))
        state.update(presence_paused=paused)
        return jsonify(paused=paused)

    @app.post("/api/door/open")
    def open_shared_door():
        """방향 B: 세대 도어락에서 택배 QR이 통과하면 세대 모듈이 이 공동현관 모터 문을 연다. Pi 안에서만."""
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(ok=False), 403
        if door_opener is None:
            return jsonify(ok=False, reason="이 로비폰에는 문이 없어요"), 409
        seconds = float((request.get_json(silent=True) or {}).get("seconds", 3))
        import threading
        threading.Thread(target=door_opener, args=(seconds,), daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/stop")
    def stop():
        """로비폰 화면 구석을 3초 누르고 '시연 끄기'를 고르면. Pi 자신의 화면에서만 (관객 폰은 못 끈다)."""
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(ok=False, reason="Pi 화면에서만 끌 수 있어요"), 403
        import threading
        from common.demo_stop import stop_demo
        print("[시연] 로비폰 화면에서 시연 끄기")
        threading.Timer(0.5, stop_demo).start()      # 응답을 먼저 보내고 끈다
        return jsonify(ok=True)

    @app.post("/api/reset")
    def reset():
        """시연용 전체 초기화: 이 로비폰의 기록(사용한 QR·오프라인 대기·출입 기록)을 지운다."""
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(ok=False), 403             # Pi 안(단지 서버)에서만
        if db_path:
            import sqlite3
            conn = sqlite3.connect(db_path, timeout=5)
            try:
                with conn:
                    for table in ("used_tokens", "pending_sync", "access_log"):
                        conn.execute(f"DELETE FROM {table}")
            except sqlite3.OperationalError:
                pass                                  # 아직 표가 없음
            finally:
                conn.close()
        AptClient.blocked = False
        state.update(status="idle", blocked=False)
        return jsonify(ok=True)

    @app.post("/api/scan")
    def scan():
        if scan_queue is None:
            return jsonify(ok=False, reason="시뮬레이션 입력이 꺼져 있어요 (--sim-scan)"), 404
        text = str((request.get_json(silent=True) or {}).get("text", "")).strip()
        if not text or len(text) > 1000:
            return jsonify(ok=False, reason="QR 문자열이 비어 있거나 너무 길어요"), 400
        scan_queue.put((text, 0.0))
        return jsonify(ok=True)

    @app.post("/api/frame")
    def frame():
        """단지 서버가 넘겨주는 발표자 iPad 카메라 프레임 (JPEG). 이 Pi 안에서만 받는다."""
        from common.remote_camera import FRAME_MAX_BYTES
        if inbox is None:
            return jsonify(ok=False, reason="이 로비폰은 다른 기기 카메라를 받지 않아요"), 404
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(ok=False), 403
        data = request.get_data()
        if not data or len(data) > FRAME_MAX_BYTES:
            return jsonify(ok=False, reason="프레임이 비었거나 너무 커요"), 400
        inbox.put(data)
        return jsonify(ok=True)

    @app.get("/camera.mjpg")
    def camera():
        def stream():
            last = None
            while True:
                jpeg = state.jpeg
                if jpeg is not None and jpeg is not last:
                    last = jpeg
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                time.sleep(0.1)
        return Response(stream(), mimetype="multipart/x-mixed-replace; boundary=frame")

    return app


def start(state: UIState, port: int, scan_queue=None, db_path=None, inbox=None) -> None:
    import flask.cli
    flask.cli.show_server_banner = lambda *args, **kwargs: None    # "Serving Flask app" 줄 숨기기
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app = create_app(state, scan_queue, db_path, inbox)
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port, threaded=True,
                                            use_reloader=False),
                     daemon=True).start()
