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


def create_app(state: UIState, scan_queue: "queue.Queue | None" = None, db_path=None, inbox=None) -> Flask:
    """scan_queue가 있으면 /api/scan 으로 QR 문자열을 받는다 (카메라 대신 테스트 패널에서).
    inbox가 있으면 /api/frame 으로 다른 기기(발표자 iPad)의 카메라 프레임을 받는다."""
    app = Flask(__name__)
    fonts_dir = Path(__file__).resolve().parent.parent / "apt_server" / "static" / "fonts"

    @app.get("/fonts/<path:name>")
    def fonts(name):
        """단지 서버와 같은 글꼴 (인터넷 없는 핫스팟에서도 보이도록 저장소에 내장)."""
        return send_from_directory(fonts_dir, name, max_age=86400)

    @app.get("/")
    def kiosk():
        from lobby import config
        return render_template("kiosk.html", lobby=state.data["lobby"], real=not config.VIRTUAL)

    @app.get("/api/presenter")
    def presenter():
        """Pi 모니터의 로비폰 화면이 확인: 발표자가 해제되면 시연 준비 화면(새 발표자 QR)으로 돌아간다."""
        import requests
        from lobby import config
        if AptClient.blocked:
            return jsonify(claimed=True)              # 네트워크 차단 시연 중에는 화면을 바꾸지 않음
        try:
            res = requests.get(f"{config.APT_SERVER_URL}/api/presenter", timeout=1.5, verify=False)
            return jsonify(claimed=bool(res.json().get("claimed", True)))
        except (requests.RequestException, ValueError):
            return jsonify(claimed=True)              # 서버가 꺼졌으면 그대로 로비폰 화면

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
