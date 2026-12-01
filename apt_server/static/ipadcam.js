// 발표자 iPad 카메라를 101동 로비 카메라나 1203호 도어락 카메라 대신 쓴다 (Pi 카메라를 고치기 전까지).
// 모든 발표 화면 왼쪽 아래에 '카메라' 버튼과 작은 미리보기가 있다. 켜 두면 어느 발표 화면에 있든
// 프레임(640×480 JPEG, 초당 5장)을 단지 서버로 보내고, QR 읽기·확인·문 열기는 Pi가 자기 카메라처럼 한다.
// 사파리는 화면을 옮길 때마다 카메라 권한을 물을 수 있다 → 설정 → Safari → 카메라 → 허용.
(() => {
  const KEY = "ipadcam";
  const FPS = 5, WIDTH = 640;
  const TARGETS = { lobby: "101동 로비", door: "1203호 도어락" };
  let st = { on: false, target: "lobby", facing: "environment", open: true };
  try { st = { ...st, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch (e) {}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) {} };
  const device = () => { try { return localStorage.getItem("deviceId") || ""; } catch (e) { return ""; } };

  const css = document.createElement("style");
  css.textContent = `
  .ipcam { position: fixed; left: 16px; bottom: 16px; z-index: 40; font-family: var(--font); color: var(--text); }
  .ipcam .pill { display: inline-flex; align-items: center; gap: 8px; min-height: 40px; padding: 0 14px 0 12px; border: 0; border-radius: var(--r);
                 background: #fff; color: var(--text); font: inherit; font-size: 14px; font-weight: 700; box-shadow: 0 4px 16px rgba(23,32,51,.18); cursor: pointer; }
  .ipcam .pill .dot { width: 8px; height: 8px; border-radius: 50%; background: #AAB1BC; }
  .ipcam.on .pill .dot { background: var(--ok); }
  .ipcam.on.err .pill .dot { background: var(--warn); }
  .ipcam .box { display: none; width: 260px; margin-bottom: 8px; background: #fff; border-radius: var(--r-lg); padding: 10px; box-sizing: border-box;
                box-shadow: 0 8px 28px rgba(23,32,51,.22); flex-direction: column; gap: 8px; }
  .ipcam.on.open .box { display: flex; }
  .ipcam video { width: 100%; aspect-ratio: 4 / 3; object-fit: cover; border-radius: var(--r); background: #222C42; display: block; }
  .ipcam .seg { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; background: var(--sunken); border-radius: var(--r); padding: 3px; }
  .ipcam .seg button, .ipcam .row button { font: inherit; font-size: 13px; min-height: 34px; border: 0; border-radius: var(--r-sm); background: transparent; color: var(--text); cursor: pointer; }
  .ipcam .seg button[aria-pressed="true"] { background: #fff; font-weight: 700; box-shadow: inset 0 0 0 1.5px var(--text); }
  .ipcam .row { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .ipcam .row button { border: 1.5px solid var(--line); background: #fff; }
  .ipcam .msg { font-size: 12px; line-height: 1.45; color: var(--text-2); margin: 0; }
  .ipcam.err .msg { color: var(--warn-ink); font-weight: 700; }`;
  document.head.appendChild(css);

  const root = document.createElement("div");
  root.className = "ipcam";
  root.innerHTML = `
    <div class="box" role="group" aria-label="iPad 카메라">
      <video playsinline muted autoplay></video>
      <div class="seg">${Object.entries(TARGETS).map(([k, v]) => `<button type="button" data-target="${k}">${v}</button>`).join("")}</div>
      <div class="row"><button type="button" data-flip>앞·뒤 카메라</button><button type="button" data-off>카메라 끄기</button></div>
      <p class="msg" aria-live="polite"></p>
    </div>
    <button type="button" class="pill"><span class="dot"></span><span class="label"></span></button>`;
  const $ = (s) => root.querySelector(s);
  const video = $("video"), msg = $(".msg");
  const canvas = document.createElement("canvas");

  let stream = null, timer = null, busy = false, sent = 0, sentAt = performance.now(), error = "";

  function draw() {
    root.classList.toggle("on", st.on);
    root.classList.toggle("open", st.open);
    root.classList.toggle("err", !!error);
    $(".label").textContent = st.on ? `카메라 · ${TARGETS[st.target]}` : "카메라 (QR 읽기)";
    root.querySelectorAll("[data-target]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.target === st.target)));
  }
  function say(text, isError) { error = isError ? text : ""; msg.textContent = text; draw(); }

  async function start() {
    stop(true);
    if (!navigator.mediaDevices?.getUserMedia) return say("이 브라우저는 카메라를 쓸 수 없어요 (https 주소로 열어 주세요)", true);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: { facingMode: { ideal: st.facing }, width: { ideal: 640 }, height: { ideal: 480 } } });
    } catch (e) {
      return say(e.name === "NotAllowedError"
        ? "카메라 권한이 없어요 · 설정 → Safari → 카메라 → 허용" : `카메라를 켤 수 없어요 (${e.name || e.message})`, true);
    }
    video.srcObject = stream;
    try { await video.play(); } catch (e) {}
    say("Pi로 보내는 중…");
    sent = 0; sentAt = performance.now();
    timer = setInterval(sendFrame, 1000 / FPS);
  }
  function stop(keepState) {
    clearInterval(timer); timer = null;
    stream?.getTracks().forEach((t) => t.stop()); stream = null;
    video.srcObject = null;
    if (!keepState) say("");
  }

  async function sendFrame() {
    if (busy || !video.videoWidth) return;
    busy = true;
    try {
      const w = Math.min(WIDTH, video.videoWidth), h = Math.round(w * video.videoHeight / video.videoWidth);
      canvas.width = w; canvas.height = h;
      canvas.getContext("2d").drawImage(video, 0, 0, w, h);
      const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.75));
      const res = await fetch(`/api/cam/frame?target=${st.target}&device=${encodeURIComponent(device())}`,
                              { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        say(body.error || `보내지 못했어요 (${res.status})`, true);
      } else {
        sent += 1;
        const now = performance.now();
        if (now - sentAt > 2000) {
          say(`${TARGETS[st.target]} 카메라로 Pi에 보내는 중 · 초당 ${Math.round(sent * 1000 / (now - sentAt))}장`);
          sent = 0; sentAt = now;
        }
      }
    } catch (e) {
      say("단지 서버에 연결할 수 없어요", true);
    }
    busy = false;
  }

  $(".pill").addEventListener("click", () => {
    if (!st.on) { st.on = true; st.open = true; save(); start(); }
    else { st.open = !st.open; save(); draw(); }       // 켜져 있으면 미리보기 접기/펴기
  });
  $("[data-off]").addEventListener("click", () => { st.on = false; save(); stop(); draw(); });
  $("[data-flip]").addEventListener("click", () => { st.facing = st.facing === "environment" ? "user" : "environment"; save(); start(); });
  root.querySelectorAll("[data-target]").forEach((b) => b.addEventListener("click", () => { st.target = b.dataset.target; save(); sent = 0; sentAt = performance.now(); draw(); }));
  // 다른 앱에 갔다 오면 카메라가 멈춘다 → 돌아오면 다시 켠다
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && st.on && (!stream || stream.getVideoTracks().every((t) => t.readyState === "ended"))) start();
  });
  window.addEventListener("pagehide", () => stop(true));

  document.body.appendChild(root);
  draw();
  if (st.on) start();
})();
