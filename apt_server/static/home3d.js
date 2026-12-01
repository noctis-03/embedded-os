// 실내 택배 배달 서비스 시연: 1203호 현관과 거실을 Three.js 모형으로 (관리사무소 3D와 같은 모양새).
// 계획서 그림 2의 배치를 그대로 옮겼다. 방 좌표는 cm (예전 SVG 그림과 같음):
//   x = 현관(0~230) → 거실(230~560), y = 안쪽 벽(0) → 현관문 벽(300), z = 높이.
// 화면 좌표로는 10cm = 1. 센서 값이 바뀌면 update()로 문·상자·기사 인형·경보를 바꾼다.
import {
  Scene, PerspectiveCamera, WebGLRenderer, Fog, HemisphereLight, DirectionalLight, Color,
  Mesh, Group, BoxGeometry, PlaneGeometry, CircleGeometry, SphereGeometry, RingGeometry, CapsuleGeometry,
  MeshStandardMaterial, MeshBasicMaterial, LineDashedMaterial, Line, BufferGeometry, Vector3,
  PCFShadowMap, MathUtils, DoubleSide, OrbitControls, CSS2DRenderer, CSS2DObject,
} from "/static/vendor/three-bundle.js";

const R = { W: 560, D: 300, E: 230, H: 220, LOW: 36, T: 12, DOOR: [70, 170] };
const S = 0.1;                                   // cm → 화면 단위
const OX = -R.W / 2, OY = -R.D / 2;              // 방 가운데를 원점으로
const P = (x, y, z = 0) => new Vector3((x + OX) * S, z * S, (y + OY) * S);

const COLORS = {
  bg: 0xE6E8EB, entryFloor: 0xDDF3E6, livingFloor: 0xF4F5F7, livingBad: 0xFBE3E1, corridor: 0xDADDE2,
  wall: 0xF2F3F5, wallTop: 0xFFFFFF, frame: 0x2A3242, glass: 0x0F766E, glassBad: 0xB42318,
  mat: 0xF3EADF, matOn: 0xEAD9C6, parcel: 0xC9A06F, courier: 0x6D3FD1, bad: 0xB42318, ok: 0x15803D,
  sofa: 0x9EAAC2, table: 0xC3C9D2, radar: 0x172033, buzzer: 0xC9564B,
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** 레이더 거리(cm) → 방 안 x 위치 (RADAR_ENTRY_MIN_CM 180cm 경계 = 중문). 예전 SVG 그림과 같은 식 */
function radarX(s) {
  if (s.y_cm == null) return s.zone === "entry" ? 100 : 400;
  const y = s.y_cm;
  return y >= 180 ? Math.max(40, R.E - 40 - (y - 180) / 220 * 150)
                  : Math.min(R.W - 50, R.W - 50 - y / 180 * (R.W - 50 - R.E - 40));
}

/** opts.lite: Pi처럼 느린 기기용 가볍게 그리기 (그림자·안티에일리어싱 끔, 배율 1, 초당 24장) */
export function createHome3D(stage, opts = {}) {
  let renderer;
  try {
    renderer = new WebGLRenderer({ antialias: !opts.lite, alpha: true, powerPreference: "high-performance" });
  } catch (e) {
    return null;                                 // WebGL이 없으면 화면이 안내 문구를 보여 준다
  }
  renderer.setPixelRatio(opts.lite ? 1 : Math.min(window.devicePixelRatio, 2));
  renderer.shadowMap.enabled = !opts.lite;
  renderer.shadowMap.type = PCFShadowMap;
  stage.appendChild(renderer.domElement);
  const labels = new CSS2DRenderer();
  Object.assign(labels.domElement.style, { position: "absolute", left: "0", top: "0", pointerEvents: "none" });
  stage.appendChild(labels.domElement);

  const scene = new Scene();
  scene.fog = new Fog(COLORS.bg, 160, 320);
  const camera = new PerspectiveCamera(28, 1, 1, 1000);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.enablePan = false;
  controls.minDistance = 55; controls.maxDistance = 160;
  controls.minPolarAngle = 0.35; controls.maxPolarAngle = 1.2;
  // 예전 그림처럼 앞(복도)-오른쪽 위에서 본다 → 높은 벽(안쪽·왼쪽)이 뒤에 있어 현관·거실이 다 보인다
  const HOME_VIEW = { pos: new Vector3(46, 78, 96), target: new Vector3(-1, 0, 4) };
  camera.position.copy(HOME_VIEW.pos); controls.target.copy(HOME_VIEW.target);

  scene.add(new HemisphereLight(0xFFFFFF, 0xB9BFC9, 1.2));
  const sun = new DirectionalLight(0xFFFFFF, 2.2);
  sun.position.set(-40, 90, 50);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -45, right: 45, top: 45, bottom: -45, far: 220 });
  scene.add(sun);

  const mat = (color, extra = {}) => new MeshStandardMaterial({ color, roughness: 0.85, metalness: 0, ...extra });
  /** cm 단위 상자: (x, y, z)는 아래쪽 모서리, w·d·h는 크기 */
  function box(x, y, z, w, d, h, color, parent = scene, extra = {}) {
    const m = new Mesh(new BoxGeometry(w * S, h * S, d * S), mat(color, extra));
    m.position.copy(P(x + w / 2, y + d / 2, z + h / 2));
    m.castShadow = true; m.receiveShadow = true;
    parent.add(m);
    return m;
  }
  /** 바닥 사각형 (cm) */
  function floor(x0, y0, x1, y1, color, z = 0) {
    const m = new Mesh(new PlaneGeometry((x1 - x0) * S, (y1 - y0) * S), mat(color));
    m.rotation.x = -Math.PI / 2;
    m.position.copy(P((x0 + x1) / 2, (y0 + y1) / 2, z));
    m.receiveShadow = true;
    scene.add(m);
    return m;
  }
  /** 바닥 점선 테두리 */
  function dashed(x0, y0, x1, y1, color, z = 0.6) {
    const g = new BufferGeometry().setFromPoints([P(x0, y0, z), P(x1, y0, z), P(x1, y1, z), P(x0, y1, z), P(x0, y0, z)]);
    const l = new Line(g, new LineDashedMaterial({ color, dashSize: 0.9, gapSize: 0.6 }));
    l.computeLineDistances();
    scene.add(l);
    return l;
  }
  function label(html, cls, pos, parent = scene) {
    const el = document.createElement("div");
    el.className = cls; el.innerHTML = html;
    const o = new CSS2DObject(el);
    o.position.copy(pos);
    parent.add(o);
    return o;
  }

  // ---------- 땅 · 복도 · 바닥 ----------
  const ground = new Mesh(new CircleGeometry(400, 64), mat(COLORS.bg));
  ground.rotation.x = -Math.PI / 2; ground.position.y = -0.05; ground.receiveShadow = true;
  scene.add(ground);
  floor(-60, R.D + R.T, 380, R.D + 150, COLORS.corridor);
  label("공용 복도", "h3floor", P(250, R.D + 95, 0));
  floor(0, 0, R.E, R.D, COLORS.entryFloor);
  dashed(6, 6, R.E - 6, R.D - 6, COLORS.ok);
  const living = floor(R.E, 0, R.W, R.D, COLORS.livingFloor);
  const entryLbl = label('<b>현관</b><small>배송 허용 구역</small>', "h3zone ok", P(130, 200, 0));
  const livingLbl = label('<b>거실</b><small>배송 금지 구역</small>', "h3zone", P(450, 200, 0));

  // ---------- 벽: 안쪽 두 면은 높게, 앞·오른쪽은 낮게 잘라 안이 보이게 (모형 집) ----------
  box(-R.T, -R.T, 0, R.W + 2 * R.T, R.T, R.H, COLORS.wall);           // 안쪽 벽 (y=0)
  box(-R.T, 0, 0, R.T, R.D, R.H, COLORS.wall);                         // 왼쪽 벽 (x=0)
  box(-R.T, R.D, 0, R.DOOR[0] + R.T, R.T, R.LOW, COLORS.wall);         // 앞 벽 (문 왼쪽)
  box(R.DOOR[1], R.D, 0, R.W + R.T - R.DOOR[1], R.T, R.LOW, COLORS.wall);   // 앞 벽 (문 오른쪽)
  box(R.W, 0, 0, R.T, R.D, R.LOW, COLORS.wall);                        // 오른쪽 벽

  // ---------- 현관문: 문틀 + 경첩(왼쪽)에서 복도 쪽으로 열리는 문짝 ----------
  box(R.DOOR[0] - 8, R.D, 0, 8, R.T, 214, COLORS.frame);
  box(R.DOOR[1], R.D, 0, 8, R.T, 214, COLORS.frame);
  box(R.DOOR[0] - 8, R.D, 206, R.DOOR[1] - R.DOOR[0] + 16, R.T, 8, COLORS.frame);
  const doorPivot = new Group();
  doorPivot.position.copy(P(R.DOOR[0], R.D + R.T / 2, 0));
  scene.add(doorPivot);
  const dl = R.DOOR[1] - R.DOOR[0];
  const doorLeaf = new Mesh(new BoxGeometry(dl * S, 206 * S, 4 * S), mat(0xF7F8FA));
  doorLeaf.position.set(dl * S / 2, 103 * S, 0); doorLeaf.castShadow = true;
  doorPivot.add(doorLeaf);
  const lock = new Mesh(new BoxGeometry(1.0, 2.4, 0.8), mat(0x1E2533));
  lock.position.set((dl - 14) * S, 105 * S, 0.5);
  doorPivot.add(lock);
  const doorLbl = label("", "h3tag", P(R.DOOR[1] + 120, R.D + 40, 20));      // 문 오른쪽 복도 (기사 이름표와 안 겹치게)

  // ---------- 중문: 유리 칸막이 두 칸 + 가운데 여닫는 문짝 ----------
  const glassMat = new MeshStandardMaterial({ color: COLORS.glass, transparent: true, opacity: 0.22, roughness: 0.1, side: DoubleSide });
  for (const [y0, y1] of [[0, 100], [200, R.D]]) {
    const g = new Mesh(new BoxGeometry(2 * S, 210 * S, (y1 - y0) * S), glassMat);
    g.position.copy(P(R.E, (y0 + y1) / 2, 105));
    scene.add(g);
    box(R.E - 2, y0, 208, 4, y1 - y0, 4, 0x5E9C95);
  }
  const innerPivot = new Group();
  innerPivot.position.copy(P(R.E, 100, 0));
  scene.add(innerPivot);
  const innerMat = new MeshStandardMaterial({ color: COLORS.glass, transparent: true, opacity: 0.32, roughness: 0.1, side: DoubleSide });
  const innerLeaf = new Mesh(new BoxGeometry(2.5 * S, 210 * S, 100 * S), innerMat);
  innerLeaf.position.set(0, 105 * S, 50 * S);
  innerPivot.add(innerLeaf);
  const innerLbl = label("", "h3tag", P(R.E, 150, 235));                    // 중문 가운데 위 (부저 이름표와 안 겹치게)

  // ---------- 부저 (현관 쪽 안쪽 벽) ----------
  const buzzer = box(120, 0, 160, 26, 8, 22, COLORS.buzzer);
  const buzzRing = new Mesh(new RingGeometry(2.2, 2.8, 40), new MeshBasicMaterial({ color: COLORS.bad, transparent: true, opacity: 0, side: DoubleSide }));
  buzzRing.position.copy(P(133, 10, 171));
  scene.add(buzzRing);
  const buzzLbl = label("", "h3tag", P(133, 4, 205));

  // ---------- 레이더 (거실 안쪽 벽) + 감지 범위(부채꼴) ----------
  box(456, 0, 150, 30, 8, 26, COLORS.radar);
  const led = new Mesh(new SphereGeometry(0.45, 12, 10), new MeshBasicMaterial({ color: 0x7C8696 }));
  led.position.copy(P(471, 9, 163));
  scene.add(led);
  const fanGeo = new BufferGeometry().setFromPoints([P(470, 8, 0.4), P(R.E + 8, R.D - 8, 0.4), P(R.W - 8, R.D - 8, 0.4),
                                                      P(470, 8, 0.4), P(R.W - 8, R.D - 8, 0.4), P(R.W - 8, 110, 0.4)]);
  const fanMat = new MeshBasicMaterial({ color: 0x2453D6, transparent: true, opacity: 0.07, side: DoubleSide, depthWrite: false });
  scene.add(new Mesh(fanGeo, fanMat));
  label("레이더 LD2410C", "h3tag muted", P(471, 4, 205));

  // ---------- 무게 매트 · 택배 ----------
  const matMesh = floor(30, 30, 150, 130, COLORS.mat, 0.3);
  dashed(30, 30, 150, 130, 0x8B5E34, 0.8);
  const parcel = box(62, 55, 0, 56, 46, 42, COLORS.parcel);
  parcel.visible = false;
  const matLbl = label("", "h3tag inner", P(30, 40, 30));                    // 매트 안쪽 모서리

  // ---------- 거실 가구 ----------
  box(270, 0, 0, 150, 24, 78, 0x94A1BB);
  box(270, 24, 0, 150, 56, 38, COLORS.sofa);
  box(300, 112, 0, 90, 46, 32, COLORS.table);

  // ---------- 택배기사 인형 ----------
  const person = new Group();
  const bodyMat = mat(COLORS.courier);
  const pBody = new Mesh(new CapsuleGeometry(1.6, 4.4, 4, 12), bodyMat);
  pBody.position.y = 3.8; pBody.castShadow = true;
  const pHead = new Mesh(new SphereGeometry(1.35, 16, 12), mat(0xF2C9A0));
  pHead.position.y = 8.1; pHead.castShadow = true;
  const pBox = new Mesh(new BoxGeometry(2.6, 2, 2), mat(COLORS.parcel));
  pBox.position.set(0, 4.4, 2); pBox.castShadow = true;
  person.add(pBody, pHead, pBox);
  const pRing = new Mesh(new RingGeometry(3.4, 4.1, 40), new MeshBasicMaterial({ color: COLORS.bad, transparent: true, opacity: 0, side: DoubleSide }));
  pRing.rotation.x = -Math.PI / 2; pRing.position.y = 0.2;
  person.add(pRing);
  const pLbl = label("", "who3d who-courier", new Vector3(0, 11.5, 0), person);
  person.visible = false;
  scene.add(person);
  let personTo = null;
  // 도어락 거부 표시 (현관문 위)
  const rejectLbl = label("", "h3tag fill no", P(120, R.D + 20, 235));
  rejectLbl.element.style.display = "none";

  // ---------- 정해진 장면 (도어락 QR을 찍었을 때) ----------
  // 센서가 아직 아무것도 감지하지 않은 동안만 보여 준다. 실제 센서 값이 바뀌면 바로 센서를 따른다.
  //  enter : 복도에서 걸어와 → 문 앞 → 현관문 열림 → 현관 안으로 들어가 선다
  //  reject: 복도에서 걸어와 → 문 앞 → 도어락 거부(빨강) → 돌아서 복도로 나간다
  const FAR = P(370, R.D + 110, 0), FRONT = P(120, R.D + 45, 0), INSIDE = P(130, 200, 0);
  let script = null, scriptDoor = false;
  function startScript(kind, opts = {}) {
    script = { kind, t0: performance.now(), ...opts };
    person.visible = true;
    person.position.copy(FAR); personTo = FRONT.clone();
    bodyMat.color.set(COLORS.courier); pBox.visible = true;
    pLbl.element.className = "who3d who-courier";
    pLbl.element.textContent = `${opts.company ? opts.company + " 기사" : "택배기사"} · 문 앞`;
    rejectLbl.element.style.display = "none";
    scriptDoor = false;
  }
  function stopScript() {
    script = null; scriptDoor = false; rejected = false;
    rejectLbl.element.style.display = "none";
    key = "";                                      // 센서 값으로 다시 그리기
    if (lastArgs) update(...lastArgs);
  }
  let rejected = false;
  function runScript(now) {
    const t = (now - script.t0) / 1000;
    const who = script.company ? `${script.company} 기사` : "택배기사";
    if (script.kind === "enter") {
      if (t > 2.4 && !scriptDoor) { scriptDoor = true; setTag(doorLbl, "현관문 열림", "fill inner"); lock.material.color.set(0x4ADE80); }
      if (t > 3.8 && personTo !== INSIDE) { personTo = INSIDE; pLbl.element.textContent = `${who} · 현관`; }
    } else {
      if (t > 2.8 && !rejected) {
        rejected = true;
        rejectLbl.element.textContent = `도어락 거부 · ${script.reason || "열 수 없는 QR"}`;
        rejectLbl.element.style.display = "";
        bodyMat.color.set(COLORS.bad); lock.material.color.set(COLORS.bad);
      }
      if (t > 5.8 && personTo !== FAR) { personTo = FAR; pLbl.element.textContent = `${who} · 돌아감`; }
      if (t > 9) stopScript();
    }
  }

  // ---------- 크기 맞추기 · 그리기 ----------
  function resize() {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h); labels.setSize(w, h);
    camera.aspect = w / h;
    camera.fov = w / h < 1.3 ? 34 : 28;            // 세로로 긴 화면에서는 조금 넓게
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(stage);
  resize();
  controls.addEventListener("end", () => { idleSince = performance.now(); });
  let idleSince = 0, bad = false, buzz = false;
  let lastDraw = 0;
  const FRAME_MS = opts.lite ? 1000 / 24 : 0;
  renderer.setAnimationLoop(() => {
    const now = performance.now();
    if (now - lastDraw < FRAME_MS) return;          // 가볍게: 초당 24장까지만
    const steps = lastDraw ? Math.min((now - lastDraw) / 16.7, 6) : 1;   // 초당 60장 기준 몇 장 지났나
    const ease = (k) => 1 - Math.pow(1 - k, steps);  // 프레임 수가 달라도 같은 빠르기로 움직이게
    lastDraw = now;
    // 발표자가 돌려 본 뒤 8초가 지나면 원래 각도로 천천히 돌아온다
    if (idleSince && now - idleSince > 8000) {
      camera.position.lerp(HOME_VIEW.pos, ease(0.04)); controls.target.lerp(HOME_VIEW.target, ease(0.04));
      if (camera.position.distanceTo(HOME_VIEW.pos) < 0.3) idleSince = 0;
    }
    if (script) runScript(now);
    doorPivot.rotation.y = MathUtils.lerp(doorPivot.rotation.y, doorOpen || scriptDoor ? -1.15 : 0, ease(0.08));
    innerPivot.rotation.y = MathUtils.lerp(innerPivot.rotation.y, innerOpen ? 1.2 : 0, ease(0.12));
    if (personTo) {
      const dx = personTo.x - person.position.x, dz = personTo.z - person.position.z;
      if (Math.hypot(dx, dz) > 0.5) person.rotation.y = Math.atan2(dx, dz);   // 걷는 쪽을 본다
      person.position.lerp(personTo, ease(0.035));
      const moving = person.position.distanceTo(personTo) > 0.3;
      pBody.position.y = 3.8 + (moving ? Math.abs(Math.sin(now / 90)) * 0.35 : 0);
    }
    const pulse = (Math.sin(now / 150) + 1) / 2;
    const ringOn = bad || rejected;
    pRing.material.opacity = ringOn ? 0.35 + 0.65 * pulse : 0;
    pRing.scale.setScalar(ringOn ? 1 + pulse * 0.25 : 1);
    buzzRing.material.opacity = buzz ? 0.3 + 0.7 * pulse : 0;
    buzzRing.scale.setScalar(buzz ? 1 + pulse * 0.6 : 1);
    buzzer.material.emissive.set(buzz && pulse > 0.5 ? 0x7A1A12 : 0x000000);
    controls.update();
    renderer.render(scene, camera);
    labels.render(scene, camera);
  });

  // ---------- 센서 값 반영 ----------
  let doorOpen = false, innerOpen = false, key = "";
  const setTag = (o, text, cls) => { o.element.className = "h3tag " + cls; o.element.textContent = text; };
  let lastArgs = null;
  function update(s, st, del, h) {
    lastArgs = [s, st, del, h];
    const idle = s.zone === "none" && !s.door_open && !(s.weight_g >= 200);
    // 정해진 장면은 센서가 조용할 때만. 실제로 문이 열리거나 사람이 감지되면 센서를 따른다
    if (script && (!idle || (script.kind === "enter" && st !== "delivering" && st !== "violation"))) {
      script = null; scriptDoor = false; rejected = false; rejectLbl.element.style.display = "none";
    }
    const k = JSON.stringify([s, st, del.company, h.buzzer, h.locked]);
    if (k === key) return;
    key = k;
    bad = st === "violation"; buzz = !!h.buzzer;
    doorOpen = !!s.door_open; innerOpen = !!s.inner_open;
    setTag(doorLbl, s.door_open ? "현관문 열림" : "현관문 닫힘", s.door_open ? "fill inner" : "");
    setTag(innerLbl, s.inner_open ? "중문 열림" : "중문 닫힘", s.inner_open ? "fill no" : "office");
    innerMat.color.set(s.inner_open ? COLORS.glassBad : COLORS.glass);
    setTag(buzzLbl, h.buzzer ? "부저 울림" : "부저", h.buzzer ? "fill no" : "muted");
    lock.material.color.set(h.locked === false ? 0x4ADE80 : 0x1E2533);
    const placed = s.weight_g >= 200;
    parcel.visible = placed;
    matMesh.material.color.set(placed ? COLORS.matOn : COLORS.mat);
    setTag(matLbl, placed ? `택배 ${(s.weight_g / 1000).toFixed(1)}kg` : "무게 매트", "inner");
    led.material.color.set(s.zone === "none" ? 0x7C8696 : 0x4ADE80);
    fanMat.color.set(s.zone === "living" ? COLORS.bad : 0x2453D6);
    fanMat.opacity = s.zone === "living" ? 0.13 : 0.07;
    living.material.color.set(bad ? COLORS.livingBad : COLORS.livingFloor);
    livingLbl.element.className = "h3zone" + (bad ? " no" : "");
    livingLbl.element.innerHTML = `<b>거실</b><small>${bad ? "들어왔어요 · 경보" : "배송 금지 구역"}</small>`;

    if (script) {                                  // 정해진 장면이 인형·문을 맡고 있는 동안
      if (scriptDoor) { setTag(doorLbl, "현관문 열림", "fill inner"); lock.material.color.set(0x4ADE80); }
      if (rejected) lock.material.color.set(COLORS.bad);
      return;
    }
    // 기사 인형: 레이더 거리값에 맞춰 선다. 사람이 없는데 문이 열려 있고 배송 중이면 복도에
    const who = del.company ? `${del.company} 기사` : "사람";
    let at = null, where = "", from = null;
    const delivering = st === "delivering" || st === "violation";
    if (s.zone !== "none") {
      const x = radarX(s);
      at = P(x, x < R.E ? 175 : 220, 0); where = x < R.E ? "현관" : "거실";
    } else if (delivering && !placed && !del.placed_g) {
      // 도어락이 열렸는데 아직 안에 아무도 없음: 택배를 든 기사가 복도에서 걸어와 현관문 앞에서 기다린다
      // (그다음은 실제 센서: 문이 열리고 레이더가 감지하면 안으로 걸어 들어간다)
      at = P(120, R.D + 45, 0); where = "문 앞"; from = P(370, R.D + 110, 0);
    } else if (s.door_open && delivering) {
      at = P(220, R.D + 80, 0); where = "복도";
    }
    person.visible = !!at;
    if (at) {
      if (!personTo) person.position.copy(from || at);
      personTo = at;
      bodyMat.color.set(bad ? COLORS.bad : COLORS.courier);
      pBox.visible = !placed;                       // 택배를 내려놓으면 손이 빈다
      pLbl.element.className = "who3d " + (bad ? "who-bad" : "who-courier");
      pLbl.element.textContent = `${who} · ${where}${s.count > 1 ? ` ${s.count}명` : ""}`;
    } else {
      personTo = null;
    }
  }
  /** 도어락 QR 사건이 새로 생겼을 때 (발표 화면이 부른다) */
  function playEnter(company) { startScript("enter", { company }); }
  function playReject(reason, company) {
    if (lastArgs && ["delivering", "violation"].includes(lastArgs[1])) {   // 배송 중이면 인형은 그대로, 거부 표시만
      rejectLbl.element.textContent = `도어락 거부 · ${reason || "열 수 없는 QR"}`;
      rejectLbl.element.style.display = "";
      setTimeout(() => { if (!script) rejectLbl.element.style.display = "none"; }, 4000);
      return;
    }
    startScript("reject", { reason, company });
  }
  return { update, playEnter, playReject };
}
export { esc };
