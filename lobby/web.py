"""로비폰 화면 (웹). 로비폰 프로그램 안에서 함께 실행된다.

    http://localhost:8000        Pi 모니터 (키오스크 모드로 전체 화면)
    http://ai-fusion.local:8000  노트북·폰에서 같은 화면 보기 (시연용)
"""
import json
import logging
import threading
import time

from flask import Flask, Response, jsonify, render_template, request

from lobby.server_client import AptClient
from lobby.ui_state import UIState


def create_app(state: UIState) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def kiosk():
        return render_template("kiosk.html", lobby=state.data["lobby"])

    @app.get("/api/state")
    def get_state():
        return jsonify(state.snapshot()[1])

    @app.get("/events")
    def events():
        """상태가 바뀔 때마다 화면에 보낸다 (Server-Sent Events)."""
        def stream():
            version = -1
            while True:
                version, data = state.wait_change(version, timeout=15)
                data["now"] = time.time()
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


def start(state: UIState, port: int) -> None:
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    app = create_app(state)
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port, threaded=True,
                                            use_reloader=False),
                     daemon=True).start()
