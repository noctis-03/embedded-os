// 시나리오 보기: 발표 때 켜는 순서 안내.
// 화면이 상태를 바꾸지 않는다. 실제 기기(폰·로비·센서)에서 일이 일어나면 단계에 체크가 되고 다음으로 넘어간다.
// 감지가 안 될 때를 대비해 '다음 단계로'로 직접 넘길 수 있다.
//
// 시나리오 = { id, name, steps: [ { who, role, what, wait?, check?(data, ctx), action?: { label, run(ctx) } } ] }
//   who    : 누가 할지 (예: "방문자 폰")       role: 그 역할 색 (resident/visitor/stranger/courier/office/inner/presenter)
//   check  : 실시간 데이터를 보고 끝났으면 true. 없으면 발표자가 '다음 단계로'를 누른다.
//   ctx.base   : 이 단계가 시작될 때의 snapshot(data)   ctx.start: 시나리오 시작 때의 snapshot
//   ctx.focus  : 단계끼리 넘겨주는 값 (예: 방금 만든 초대 id)   ctx.since: 이 단계 시작 시각(ms)
import { esc } from "/static/scene3d.js";

const ROLE_VAR = { resident: "--resident", visitor: "--visitor", stranger: "--stranger", courier: "--courier", office: "--office",
                   inner: "--inner", presenter: "--text" };

export function mountScenario({ root, scenarios, storeKey, snapshot, timeOf, onChange }) {
  let pick = 0, at = 0, done = [], ctx = null, last = null;
  try {
    const saved = JSON.parse(localStorage.getItem(storeKey) || "null");
    if (saved && scenarios[saved.pick]) pick = saved.pick;
  } catch (e) {}

  function begin(i) {
    pick = i; at = 0; done = [];
    ctx = last ? { base: snapshot(last), start: snapshot(last), focus: {}, since: Date.now() } : null;
    try { localStorage.setItem(storeKey, JSON.stringify({ pick })); } catch (e) {}
    draw();
  }
  function advance(data) {
    done[at] = data ? timeOf(data) : "";
    at += 1;
    if (ctx && data) { ctx.base = snapshot(data); ctx.since = Date.now(); }
    draw();
  }

  function draw() {
    const sc = scenarios[pick];
    const step = sc.steps[at];
    const finished = at >= sc.steps.length;
    root.innerHTML = `
      <div><h2>시나리오</h2><div class="muted">실제 기기가 감지하면 자동으로 체크돼요</div></div>
      <div class="picks">${scenarios.map((s, i) => `<button type="button" data-pick="${i}" aria-pressed="${i === pick}">${esc(s.name)}</button>`).join("")}</div>
      <div class="steps">${sc.steps.map((s, i) => {
        if (i < at) return `<div class="st done"><i aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"></path></svg></i><span><b>${esc(s.who)}</b> · ${esc(s.what)}</span><time>${esc(done[i] || "")}</time></div>`;
        if (i === at) return `<div class="now">
            <span class="lbl">${i + 1} · 지금 할 일</span>
            <span class="what">${esc(s.what)}</span>
            <span class="who" style="--who: var(${ROLE_VAR[s.role] || "--text"})">${esc(s.who)}</span>
            ${s.action ? `<button type="button" class="btn dark" data-action>${esc(s.action.label)}</button>` : ""}
            <span class="wait">${esc(s.check ? (s.wait || "기기가 감지하면 자동으로 넘어가요") : "확인했으면 ‘다음 단계로’를 눌러 주세요")}</span>
          </div>`;
        return `<div class="st"><i>${i + 1}</i><span>${esc(s.what)}</span></div>`;
      }).join("")}
      ${finished ? `<div class="fin">시나리오 끝 · ${esc(sc.done || "다른 시나리오를 고르거나 처음부터 다시 해요")}</div>` : ""}</div>
      <div class="foot">
        <button type="button" class="btn dark" data-next style="flex:1" ${finished ? "disabled" : ""}>다음 단계로</button>
        <button type="button" class="btn" data-reset>처음부터</button>
      </div>`;
    root.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => begin(+b.dataset.pick)));
    root.querySelector("[data-next]").addEventListener("click", () => advance(last));
    root.querySelector("[data-reset]").addEventListener("click", () => begin(pick));
    const act = root.querySelector("[data-action]");
    if (act) act.addEventListener("click", async () => {
      act.disabled = true;
      try { await step.action.run(ctx); } catch (e) {}
      act.disabled = false;
    });
    onChange?.({ scenario: sc, step: finished ? null : step, ctx });
  }

  function update(data) {
    last = data;
    if (!ctx) { ctx = { base: snapshot(data), start: snapshot(data), focus: {}, since: Date.now() }; draw(); }
    const sc = scenarios[pick];
    const step = sc.steps[at];
    if (!step || !step.check) return;
    let ok = false;
    try { ok = !!step.check(data, ctx); } catch (e) {}
    if (ok) advance(data);
  }

  draw();
  return { update, current: () => ({ scenario: scenarios[pick], step: scenarios[pick].steps[at], ctx }) };
}

/** 자유 시연 / 시나리오 보기 전환. 고른 방식은 주소(#scenario)와 기기에 기억한다 */
export function modeSwitch(box, storeKey, onMode) {
  let mode = location.hash === "#scenario" ? "scenario" : location.hash === "#free" ? "free" : null;
  if (!mode) { try { mode = localStorage.getItem(storeKey) || "free"; } catch (e) { mode = "free"; } }
  const set = (m) => {
    mode = m;
    box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === m)));
    try { localStorage.setItem(storeKey, m); } catch (e) {}
    history.replaceState(null, "", m === "scenario" ? "#scenario" : location.pathname + location.search);
    onMode(m);
  };
  box.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => set(b.dataset.mode)));
  set(mode);
}
