import {
  Scene, PerspectiveCamera, CircleGeometry, WebGLRenderer, Color, Fog, HemisphereLight, DirectionalLight,
  Mesh, Group, BoxGeometry, PlaneGeometry, CylinderGeometry, SphereGeometry, RingGeometry,
  CapsuleGeometry, MeshStandardMaterial, MeshBasicMaterial, LineDashedMaterial, Line,
  BufferGeometry, QuadraticBezierCurve3, Vector3, EdgesGeometry, LineSegments,
  PCFShadowMap, MathUtils, DoubleSide, OrbitControls, CSS2DRenderer, CSS2DObject,
} from "/static/vendor/three-bundle.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export function eventText(e) {
  const unit = e.unit ? `${e.unit.ho}호` : "";
  if (e.reason.startsWith("중복 사용")) return { cls: "warn", title: "중복 사용 경고", short: "중복 사용 경고" };
  if (e.door) return e.allowed ? { cls: "ok", door: true, title: `도어락 열림 · ${unit} 현관`, short: `도어락 열림 · ${unit}` }
                           : { cls: "no", door: true, title: `도어락 거부 · ${unit}`, short: `도어락 거부 · ${unit}` };
  if (e.reason.startsWith("방문 끝")) return { cls: "ok", out: true, title: `방문자 나감${unit ? " · " + unit : ""}`, short: `나감${unit ? " · " + unit : ""}` };
  if (e.allowed) {
    const what = e.kind === "parcel" ? "택배" : "방문자";
    const off = e.reason.includes("오프라인") ? " (오프라인)" : "";
    return { cls: "ok", title: `${what} 입장${off}${unit ? " · " + unit : ""}`, short: `문 열림${unit ? " · " + unit : ""}` };
  }
  const why = e.reason.replace(/\s*\(.*\)$/, "");
  return { cls: "no", title: `거부 · ${why}`, short: `거부 · ${why}` };
}

/** stage 안에 단지 3D 장면을 만든다. viewsBox가 있으면 시점 버튼을 넣는다.
 *  돌려주는 함수로 서버 상태(applyLobbies, applyUnits)와 사건(playEvent)을 반영한다. */
/** opts.near: 그 동 공동현관을 가까이서 보는 고정 시점 (Pi 모니터)
 *  opts.lite: Pi처럼 느린 기기용 가볍게 그리기 (그림자·안티에일리어싱 끔, 배율 1, 초당 24장, 다른 동 창문 생략) */
export function createScene(stage, CX, viewsBox, opts = {}) {

// ---------- 기본 장면 ----------
let renderer;
try {
  renderer = new WebGLRenderer({ antialias: !opts.lite, alpha: true, powerPreference: "high-performance" });
} catch (e) {
  const fb = stage.querySelector(".fallback");
  if (fb) fb.style.display = "flex";
  return null;
}
renderer.setPixelRatio(opts.lite ? 1 : Math.min(window.devicePixelRatio, 2));
renderer.shadowMap.enabled = !opts.lite;
renderer.shadowMap.type = PCFShadowMap;
stage.appendChild(renderer.domElement);

const labels = new CSS2DRenderer();
Object.assign(labels.domElement.style, { position: "absolute", left: "0", top: "0", pointerEvents: "none" });
stage.appendChild(labels.domElement);

const scene = new Scene();
// 땅 끝이 보이지 않게: 땅은 아주 넓게, 먼 곳은 무대 배경과 같은 색 안개로 녹인다
const HORIZON = 0xE6E8EB;                     // = 발표 화면 배경(--bg), 무대 CSS 배경과 같아야 함
scene.fog = new Fog(HORIZON, 170, 440);
// 시야각을 좁히고 그만큼 멀리서 본다 → 가장자리 건물이 기울어 보이지 않는다 (모형처럼)
const BASE_FOV = 22;
const camera = new PerspectiveCamera(BASE_FOV, 1, 1, 2000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.47;
controls.minDistance = 32;
controls.maxDistance = 290;

// 해는 왼쪽 앞 높은 곳: 윗면 가장 밝게, 앞면 중간, 오른쪽 옆면 어둡게. 높아서 그림자가 짧다
scene.add(new HemisphereLight(0xFFFFFF, 0xB9BFC9, 1.15));
const sun = new DirectionalLight(0xFFFFFF, 2.5);
sun.position.set(-28, 85, 48);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
sun.shadow.radius = 3;
sun.shadow.bias = -0.0005;
Object.assign(sun.shadow.camera, { left: -70, right: 70, top: 70, bottom: -70, far: 220 });
scene.add(sun);

const mat = (color, extra = {}) => new MeshStandardMaterial({ color, roughness: 0.85, ...extra });
function box(w, h, d, color, x, y, z, parent = scene, extra) {
  const m = new Mesh(new BoxGeometry(w, h, d), mat(color, extra));
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  parent.add(m);
  return m;
}
function label(html, cls, parent, x, y, z) {
  const el = document.createElement("div");
  el.className = cls;
  el.innerHTML = html;
  const obj = new CSS2DObject(el);
  obj.position.set(x, y, z);
  parent.add(obj);
  return obj;
}

const WIN_IDLE = 0xDCE2E9;              // 평소 창: 벽과 거의 같은 색 (잡음 줄이기)
const LINK_ON = 0x5B6474;               // 로비폰↔서버 선: 역할과 무관한 중립색

// 땅과 길
const ground = new Mesh(new CircleGeometry(1500, 64), mat(0xE9ECEF));
ground.rotation.x = -Math.PI / 2;
ground.receiveShadow = true;
scene.add(ground);
box(3000, 0.05, 7, 0xD5D9DF, 0, 0.03, 13);                             // 단지 앞 도로 (끝은 안개 속)
for (let x = -420; x < 420; x += 6) box(3, 0.06, 0.25, 0xF7F8FA, x, 0.06, 13);
box(3.2, 0.04, 6, 0xDDE0E5, 0, 0.03, 6.6);                             // 101동 현관 앞 길

// ---------- 동 ----------
const W = 16, D = 6, LOBBY_H = 2.4, FLOOR_H = 1.2;
const H = LOBBY_H + CX.floors * FLOOR_H;
const SPOTS = [[0, 0], [-38, -12], [38, -12], [-70, -34], [70, -34]];
const buildings = {};
const windows = {};                     // "101-1203" → 창 메시

CX.dongs.forEach((dong, i) => {
  const real = dong === CX.real;
  const g = new Group();
  const [gx, gz] = SPOTS[i] || [i * 30, -20];
  g.position.set(gx, 0, gz);
  scene.add(g);
  if (i > 0) box(3.2, 0.04, 6, 0xDDE0E5, 0, 0.03, D / 2 + 3, g);

  const body = box(W, H, D, real ? 0xFFFFFF : 0xF4F5F7, 0, H / 2, 0, g);
  const edges = new LineSegments(new EdgesGeometry(body.geometry), new MeshBasicMaterial({ color: real ? 0x172033 : 0xD5D9DF }));
  edges.position.copy(body.position);
  g.add(edges);
  box(W + 0.6, 0.5, D + 0.6, real ? 0x172033 : 0xDDE1E6, 0, H + 0.25, 0, g);    // 지붕
  box(W + 0.2, LOBBY_H, D + 0.2, real ? 0x2A3550 : 0xE3E6EA, 0, LOBBY_H / 2, 0, g); // 1층 로비

  // 세대 창 (앞면). 근접 시점에서는 보이는 동만 (Pi에서 메시 수를 줄인다)
  const cell = W / CX.units;
  for (let f = 1; f <= (opts.near && dong !== opts.near ? 0 : CX.floors); f++) {
    for (let u = 1; u <= CX.units; u++) {
      const m = new Mesh(new PlaneGeometry(cell - 1.1, 0.62),
        new MeshStandardMaterial({ color: WIN_IDLE, roughness: 0.5, metalness: 0, emissive: 0x000000 }));
      m.position.set(-W / 2 + (u - 0.5) * cell, LOBBY_H + (f - 1) * FLOOR_H + FLOOR_H * 0.55, D / 2 + 0.02);
      g.add(m);
      windows[`${dong}-${f}${String(u).padStart(2, "0")}`] = m;
    }
  }

  // 현관: 캐노피, 유리문 두 짝, 로비폰
  box(5, 0.25, 2.4, real ? 0x172033 : 0xD5D9DF, 0, LOBBY_H + 0.15, D / 2 + 1.2, g);
  const glass = { color: 0xA7D3CC, transparent: true, opacity: 0.8, roughness: 0.2 };
  const doorL = box(1.15, 2.1, 0.12, 0xA7D3CC, -0.58, 1.05, D / 2 + 0.16, g, glass);
  const doorR = box(1.15, 2.1, 0.12, 0xA7D3CC, 0.58, 1.05, D / 2 + 0.16, g, glass);
  const kiosk = box(0.45, 1.5, 0.35, 0x2A2F3A, 2.3, 0.75, D / 2 + 1.8, g);
  const screen = new Mesh(new PlaneGeometry(0.34, 0.46), new MeshBasicMaterial({ color: 0x6B7280 }));
  screen.position.set(2.3, 1.15, D / 2 + 1.98);
  g.add(screen);

  const tag = label(`<span class="dot" data-dot></span>${dong}동 <small>${real ? "실제 기기 · Pi" : "가상 로비폰"}</small>`,
                    "tag3d" + (real ? " real" : ""), g, 0, H + 3, 0);
  const bubble = label("", "bubble3d", g, 2.3, 6.2, D / 2 + 1.8);   // 사람 모형 이름표(높이 2.5)와 겹치지 않게
  bubble.element.style.opacity = "0";

  buildings[dong] = { g, real, doorL, doorR, screen, tag, bubble, kioskWorld: new Vector3(gx + 2.3, 1.6, gz + D / 2 + 1.8),
                      doorOpenUntil: 0, flashUntil: 0, flashColor: 0, online: null, bubbleUntil: 0 };
});

// 관리사무소 (단지 서버)
const office = new Group();
office.position.set(0, 0, 26);
scene.add(office);
box(10, 4, 6, 0xFFFFFF, 0, 2, 0, office);
box(10.6, 0.4, 6.6, 0x0F766E, 0, 4.2, 0, office);
for (let x = -3.5; x <= 3.5; x += 2.3) {
  const w = new Mesh(new PlaneGeometry(1.5, 1.6), mat(0xC9D3DD));
  w.position.set(x, 2.2, -3.01);
  w.rotation.y = Math.PI;
  office.add(w);
}
label(`관리사무소 <small>단지 서버</small>`, "tag3d", office, 0, 6.2, 0);
const officeTop = new Vector3(0, 4.6, 26);
const officeRing = new Mesh(new RingGeometry(1, 1.4, 40), new MeshBasicMaterial({ color: 0xB45309, transparent: true, opacity: 0, side: DoubleSide }));
officeRing.rotation.x = -Math.PI / 2;
officeRing.position.set(0, 0.1, 26);
scene.add(officeRing);
let officeWarnUntil = 0;

// 택배 차량 · 나무 (장식)
const truck = new Group();
truck.position.set(-16, 0, 13);
scene.add(truck);
box(5, 2.4, 2.4, 0xFFFFFF, 0, 1.5, 0, truck);
box(1.8, 1.8, 2.3, 0x6D3FD1, 3.4, 1.2, 0, truck);
box(5.02, 0.4, 2.42, 0x6D3FD1, 0, 1.2, 0, truck);
[[-58, 6], [-64, -2], [58, 6], [64, -4], [-16, -30], [18, -32], [-20, 4], [20, 4]].forEach(([x, z]) => {
  box(0.4, 1.6, 0.4, 0xA3988C, x, 0.8, z);
  const crown = new Mesh(new SphereGeometry(1.6, 16, 12), mat(0xA9C7AE));
  crown.position.set(x, 2.8, z);
  crown.castShadow = true;
  scene.add(crown);
});

// 로비폰 ↔ 단지 서버 연결선 (공중 호)
Object.values(buildings).forEach((b) => {
  const start = b.kioskWorld, end = officeTop;
  const mid = start.clone().add(end).multiplyScalar(0.5);
  mid.y = 14 + start.distanceTo(end) * 0.12;
  b.curve = new QuadraticBezierCurve3(start, mid, end);
  const geo = new BufferGeometry().setFromPoints(b.curve.getPoints(60));
  b.link = new Line(geo, new LineDashedMaterial({ color: LINK_ON, dashSize: 0.8, gapSize: 0.5 }));
  b.link.computeLineDistances();
  scene.add(b.link);
  b.packet = new Mesh(new SphereGeometry(0.25, 12, 10), new MeshBasicMaterial({ color: 0x172033 }));
  scene.add(b.packet);
  b.packetT = Math.random();
});

// ---------- 시점 ----------
const VIEWS = { "전체": { pos: [48, 88, 182], target: [0, 10, -8] } };
CX.dongs.forEach((dong) => {
  const p = buildings[dong].g.position;
  VIEWS[`${dong}동`] = { pos: [p.x + 60, 26, p.z + 78], target: [p.x, 10, p.z] };
});
// 시점 버튼에는 없지만 자동 따라가기가 쓰는 시점 (관리사무소 경고)
const EXTRA_VIEWS = { "관리사무소": { pos: [office.position.x + 34, 24, office.position.z + 52], target: [office.position.x, 3, office.position.z] } };
let tween = null;
function goView(name, instant) {
  const v = VIEWS[name] || EXTRA_VIEWS[name];
  if (!v) return;
  viewsBox?.querySelectorAll("button[data-view]").forEach((b) => b.classList.toggle("on", b.dataset.view === name));
  if (instant) {
    camera.position.set(...v.pos);
    controls.target.set(...v.target);
    return;
  }
  tween = { from: camera.position.clone(), fromT: controls.target.clone(), to: new Vector3(...v.pos),
            toT: new Vector3(...v.target), t: 0 };
}
Object.keys(VIEWS).forEach((name) => {
  if (!viewsBox) return;
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = name;
  b.dataset.view = name;
  b.addEventListener("click", () => { handsOff(); goView(name); });
  viewsBox.appendChild(b);
});
goView("전체", true);
if (opts.near && buildings[opts.near]) {
  // 공동현관 앞 근접 시점: 로비 문·사람 모형·말풍선이 크게 보이게
  const p = buildings[opts.near].g.position;
  EXTRA_VIEWS["근접"] = { pos: [p.x + 15, 9, p.z + D / 2 + 24], target: [p.x - 1, 3.5, p.z + D / 2 + 1] };
  controls.minDistance = 10;
  goView("근접", true);
  // 가까이서 보면 로비폰↔서버 선과 움직이는 점이 화면을 가로질러 떠 보인다 → 근접 시점에서는 감춘다
  Object.values(buildings).forEach((b) => { b.link.visible = false; b.packet.visible = false; });
}

// ---------- 자동 따라가기 (관리사무소 시연 본 화면) ----------
// 사건이 생기면 그 동으로 확대하고, 8초 동안 조용하면 전체로 돌아온다.
// 발표자가 화면을 끌거나 시점 버튼을 누르면 20초 동안은 카메라를 건드리지 않는다.
const FOLLOW_BACK_MS = 8000, HANDS_OFF_MS = 20000;
let follow = !!viewsBox, handsOffUntil = 0, backTimer = null;
function handsOff() { handsOffUntil = performance.now() + HANDS_OFF_MS; clearTimeout(backTimer); }
controls.addEventListener("start", handsOff);
if (viewsBox) {
  try { follow = localStorage.getItem("office:follow") !== "0"; } catch (e) {}
  const fb = document.createElement("button");
  fb.type = "button";
  fb.className = "follow";
  fb.innerHTML = '<i aria-hidden="true"></i>자동 따라가기';
  const draw = () => fb.setAttribute("aria-pressed", String(follow));
  fb.addEventListener("click", () => {
    follow = !follow; draw();
    try { localStorage.setItem("office:follow", follow ? "1" : "0"); } catch (e) {}
    if (!follow) clearTimeout(backTimer);
  });
  draw();
  viewsBox.appendChild(fb);
}
/** 자동 따라가기가 켜져 있으면 view로 날아가고 true (애니메이션은 도착할 즈음 시작) */
function followTo(view) {
  if (!follow || performance.now() < handsOffUntil) return false;
  goView(view);
  clearTimeout(backTimer);
  backTimer = setTimeout(() => { if (follow && performance.now() >= handsOffUntil) goView("전체"); }, FOLLOW_BACK_MS);
  return true;
}

// ---------- 사건 애니메이션 ----------
const walkers = [];
const rings = [];
// 사람 모형: 허용된 택배 = 택배기사(보라), 허용된 방문자 = 방문자(주황),
// 거부된 QR = 시스템이 누군지 확인하지 못한 사람 = 미확인 방문자(회색). 문 앞까지 왔다가 돌아간다.
const WHO = { courier: ["택배기사", 0x6D3FD1], visitor: ["방문자", 0xC2410C], stranger: ["미확인 방문자", 0x475467] };
function spawnWalker(b, kind, allowed = true, leaving = false) {
  const g = new Group();
  const who = !allowed ? "stranger" : kind === "parcel" ? "courier" : "visitor";
  const [name, color] = WHO[who];
  const bodyM = new Mesh(new CapsuleGeometry(0.32, 0.8, 4, 10), mat(color));
  bodyM.position.y = 0.75;
  const head = new Mesh(new SphereGeometry(0.26, 14, 10), mat(0xF2C9A0));
  head.position.y = 1.55;
  g.add(bodyM, head);
  if (who === "courier") box(0.6, 0.45, 0.45, 0xD9A55B, 0, 0.9, 0.42, g);
  g.children.forEach((c) => (c.castShadow = true));
  const tag = label(esc(name), `who3d who-${who}`, g, 0, 2.5, 0);
  const base = b.g.position;
  const from = new Vector3(base.x + 1.4, 0, base.z + D / 2 + 6.5);
  // 거부되면 문 앞(카메라 앞)에서 멈췄다가 돌아간다
  const to = allowed ? new Vector3(base.x, 0, base.z + D / 2 - 0.4) : new Vector3(base.x + 0.4, 0, base.z + D / 2 + 2.2);
  if (leaving) {                                    // 나가기: 문 안에서 밖으로
    g.position.copy(to); g.lookAt(from.x, 0, from.z); scene.add(g);
    walkers.push({ g, tag, from: to, to: from, t: 0, back: false });
    return;
  }
  g.position.copy(from);
  g.lookAt(to.x, 0, to.z);
  scene.add(g);
  walkers.push({ g, tag, from, to, t: 0, back: !allowed });
}
function spawnRing(pos, color) {
  const m = new Mesh(new RingGeometry(0.6, 1, 48), new MeshBasicMaterial({ color, transparent: true, side: DoubleSide }));
  m.rotation.x = -Math.PI / 2;
  m.position.set(pos.x, 0.12, pos.z);
  scene.add(m);
  rings.push({ m, t: 0 });
}
const unitPulse = {};                   // "101-1203" → 끝나는 시각

function playEvent(e) {
  const text = eventText(e);
  const view = text.cls === "warn" ? "관리사무소" : buildings[e.dong] ? `${e.dong}동` : null;
  if (view && followTo(view)) setTimeout(() => showEvent(e, text), 450);   // 카메라가 도착할 즈음
  else showEvent(e, text);
}
function showEvent(e, text) {
  const b = buildings[e.dong];
  if (text.cls === "warn") {
    officeWarnUntil = performance.now() + 6000;
    spawnRing(office.position, 0xB45309);
  }
  if (!b) return;
  const now = performance.now();
  b.bubble.element.className = "bubble3d " + text.cls;
  b.bubble.element.textContent = text.short;
  b.bubble.element.style.opacity = "1";
  b.bubbleUntil = now + 4500;
  if (text.cls === "warn") return;
  if (text.door) {                                 // 세대 도어락(실내 배송): 로비 문은 그대로, 그 세대 창문만 깜빡인다
    if (e.unit) unitPulse[`${e.unit.dong}-${e.unit.ho}`] = now + 9000;
    return;
  }
  if (text.out) {                                  // 방문자가 '나가기': 문이 열리고 방문자가 걸어 나온다
    b.doorOpenUntil = now + 3200;
    spawnWalker(b, "visitor", true, true);
    return;
  }
  b.flashUntil = now + 2500;
  b.flashColor = e.allowed ? 0x15803D : 0xB42318;
  if (e.allowed) {
    b.doorOpenUntil = now + 3200;
    spawnWalker(b, e.kind);
    if (e.unit) unitPulse[`${e.unit.dong}-${e.unit.ho}`] = now + 9000;
  } else {
    spawnRing(b.g.position.clone().add(new Vector3(0, 0, D / 2 + 2.5)), 0xB42318);
    spawnWalker(b, e.kind, false);
  }
}

// ---------- 서버 상태 반영 ----------
const UNIT_COLORS = { invited: 0x9DB4EE, opened: 0x2453D6, entered: 0x15803D };
let unitState = {};
const unitLabels = {};

function applyUnits(units) {
  unitState = {};
  units.forEach((u) => {
    const key = `${u.dong}-${u.ho}`;
    if (windows[key]) unitState[key] = u;
  });
  Object.keys(unitLabels).forEach((key) => {
    if (!unitState[key] || unitState[key].state === "invited") {
      unitLabels[key].removeFromParent();
      delete unitLabels[key];
    }
  });
  Object.entries(unitState).forEach(([key, u]) => {
    if (u.state === "invited") return;
    const text = `${u.ho}호 · ${u.guest} ${u.state === "entered" ? u.at + " 입장" : "링크 열림"}`;
    if (!unitLabels[key]) {
      const w = windows[key];
      unitLabels[key] = label("", "unit3d", w.parent, w.position.x + 2.8, w.position.y, w.position.z + 0.3);
    }
    unitLabels[key].element.textContent = text;
  });
}

function applyLobbies(lobbies) {
  lobbies.forEach((l) => {
    const b = buildings[l.dong];
    if (!b) return;
    b.online = l.online;
    b.link.material.color.set(l.online ? LINK_ON : 0xC3C9D2);
    b.link.material.dashSize = l.online ? 0.8 : 0.25;
    b.link.material.gapSize = l.online ? 0.5 : 0.9;
    b.packet.visible = l.online && !opts.near;
    const dot = b.tag.element.querySelector("[data-dot]");
    dot.className = "dot " + (l.online ? "on" : "off");
  });
}

// ---------- 그리기 ----------
function resize() {
  const w = stage.clientWidth, h = stage.clientHeight;
  renderer.setSize(w, h);
  labels.setSize(w, h);
  camera.aspect = w / h;
  // 좁은 화면(iPad 세로·옆 패널이 있을 때)에서도 세 동이 다 들어오게 가로 시야를 유지한다
  const H_FOV = 2 * Math.atan(Math.tan(MathUtils.degToRad(BASE_FOV) / 2) * 1.6);
  camera.fov = opts.near ? (camera.aspect < 1 ? 46 : 36)       // 공동현관 근접: 세 동을 다 넣지 않는다
    : camera.aspect >= 1.6 ? BASE_FOV
    : Math.min(70, MathUtils.radToDeg(2 * Math.atan(Math.tan(H_FOV / 2) / camera.aspect)));
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(stage);
resize();

const tmp = new Color();
let lastFrame = performance.now();
const FRAME_MS = opts.lite ? 1000 / 24 : 0;
renderer.setAnimationLoop(() => {
  const now = performance.now();
  if (now - lastFrame < FRAME_MS) return;          // 가볍게: 초당 24장까지만
  const dt = Math.min((now - lastFrame) / 1000, 0.1);
  lastFrame = now;

  if (tween) {
    tween.t = Math.min(1, tween.t + dt / 1.1);
    const k = MathUtils.smootherstep(tween.t, 0, 1);
    camera.position.lerpVectors(tween.from, tween.to, k);
    controls.target.lerpVectors(tween.fromT, tween.toT, k);
    if (tween.t >= 1) tween = null;
  }

  Object.values(buildings).forEach((b) => {
    const open = now < b.doorOpenUntil ? 1 : 0;
    const k = 1 - Math.pow(0.88, dt * 60);          // 프레임 수(Pi 24장/iPad 60장)와 상관없이 같은 빠르기
    b.doorL.position.x = MathUtils.lerp(b.doorL.position.x, -0.58 - open * 1.1, k);
    b.doorR.position.x = MathUtils.lerp(b.doorR.position.x, 0.58 + open * 1.1, k);
    if (now < b.flashUntil) {
      const on = Math.floor(now / 180) % 2 === 0;
      b.screen.material.color.set(on ? b.flashColor : 0xFFFFFF);
    } else {
      b.screen.material.color.set(b.online === false ? 0x4B5563 : 0xE2E8F0);
    }
    if (b.bubbleUntil && now > b.bubbleUntil) {
      b.bubble.element.style.opacity = "0";
      b.bubbleUntil = 0;
    }
    if (b.packet.visible) {
      b.packetT = (b.packetT + dt * 0.35) % 1;
      b.packet.position.copy(b.curve.getPoint(b.packetT));
    }
  });

  Object.entries(windows).forEach(([key, w]) => {
    const u = unitState[key];
    const pulse = unitPulse[key] && now < unitPulse[key];
    const base = u ? UNIT_COLORS[u.state] : WIN_IDLE;
    if (pulse) {
      const k = (Math.sin(now / 160) + 1) / 2;
      w.material.color.set(0x15803D);
      w.material.emissive.set(tmp.set(0x15803D).multiplyScalar(0.3 + 0.7 * k));
    } else {
      w.material.color.set(base);
      w.material.emissive.set(u ? tmp.set(base).multiplyScalar(0.35) : 0x000000);
    }
  });

  officeRing.material.opacity = now < officeWarnUntil ? 0.5 + 0.5 * Math.sin(now / 150) : 0;

  for (let i = walkers.length - 1; i >= 0; i--) {
    const w = walkers[i];
    w.t += dt / 2.6;
    if (!w.back) {                                  // 허용: 문 안으로 들어간다
      w.g.position.lerpVectors(w.from, w.to, Math.min(w.t, 1));
    } else if (w.t < 1) {                           // 거부: 문 앞까지 와서
      w.g.position.lerpVectors(w.from, w.to, w.t);
    } else if (w.t < 1.7) {                         // 멈춰 서 있다가
      w.g.position.copy(w.to);
    } else {                                        // 돌아서 나간다
      if (!w.turned) { w.g.lookAt(w.from.x, 0, w.from.z); w.turned = true; }
      w.g.position.lerpVectors(w.to, w.from, Math.min((w.t - 1.7) / 0.9, 1));
    }
    const moving = w.back ? (w.t < 1 || w.t >= 1.7) : w.t < 1;
    w.g.position.y = moving ? Math.abs(Math.sin(w.t * 18)) * 0.08 : 0;
    if (w.t > (w.back ? 2.7 : 1.15)) {
      w.g.remove(w.tag);                            // 이름표(DOM)도 함께 지운다
      scene.remove(w.g);
      walkers.splice(i, 1);
    }
  }
  for (let i = rings.length - 1; i >= 0; i--) {
    const r = rings[i];
    r.t += dt / 1.4;
    r.m.scale.setScalar(1 + r.t * 4);
    r.m.material.opacity = Math.max(0, 1 - r.t);
    if (r.t >= 1) {
      scene.remove(r.m);
      rings.splice(i, 1);
    }
  }

  controls.update();
  renderer.render(scene, camera);
  labels.render(scene, camera);
});

return { applyLobbies, applyUnits, playEvent, goView };
}
