// 관리사무소 알림 카드: 로비·도어락에서 판정이 날 때만 화면 오른쪽 아래에 잠깐 뜬다.
// 문 열림 6초, 거부·경고 10초 뒤 사라진다. 카드를 누르면 고정, X로 닫기. 최대 3장 (3D 창이 있으면 2장).
// 카드 위에는 관리사무소 3D 단지를 작게 띄워, 그 동으로 카메라가 날아가 사건(문 열림·거부)을 실시간으로 보여 준다.
import { createScene, eventText, esc } from "/static/scene3d.js";

const ICON = {
  visitor: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="8" r="4"></circle><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"></path></svg>',
  parcel: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.2" stroke-linejoin="round" aria-hidden="true"><path d="M3 7l9-4 9 4v10l-9 4-9-4z"></path><path d="M3 7l9 4 9-4M12 11v10"></path></svg>',
  unknown: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7"></rect><rect x="14" y="3" width="7" height="7"></rect><rect x="3" y="14" width="7" height="7"></rect><path d="M14 14h3v3h-3zM20 20h.01"></path></svg>',
};
const MAX = 3;

/** skipDoor: 세대 도어락(실내 배송) 사건은 카드로 띄우지 않는다 (실내 배송 시연 화면이 이미 크게 보여 준다) */
export function startOfficePop({ pollMs = 1200, cx = null, skipDoor = false } = {}) {
  const box = document.createElement("div");
  box.className = "pops";
  box.setAttribute("aria-live", "polite");
  document.body.appendChild(box);
  let lastId = null;

  // ---- 작은 3D 단지 (사건이 있을 때만 보인다) ----
  let mini = null, scene = null, hideTimer = null, live = null;
  if (cx) {
    mini = document.createElement("div");
    mini.className = "popscene";
    mini.innerHTML = `<div class="popscene-hd"><span class="pop-from">관리사무소 · 3D 단지</span><span class="popscene-live">실시간</span></div>
      <div class="popscene-stage"><div class="fallback">3D를 표시할 수 없어요</div></div>`;
    box.appendChild(mini);
  }
  function showScene(e) {
    if (!mini) return;
    if (!scene) {                                  // 처음 사건이 올 때 만든다 (평소엔 그리지 않음)
      scene = createScene(mini.querySelector(".popscene-stage"), cx, null);
      if (live && scene) { scene.applyLobbies(live.lobbies); scene.applyUnits(live.units); }
    }
    mini.classList.add("on");
    if (scene) {
      if (e.dong && cx.dongs.includes(e.dong)) scene.goView(`${e.dong}동`);
      setTimeout(() => scene.playEvent(e), 350);   // 카메라가 도착할 즈음
    }
    clearTimeout(hideTimer);
    hideTimer = setTimeout(maybeHide, 1000);
  }
  function maybeHide() {                           // 카드가 다 닫히면 3D도 숨긴다
    if (!mini) return;
    if (box.querySelector(".pop:not(.out)")) { hideTimer = setTimeout(maybeHide, 800); return; }
    mini.classList.remove("on");
    scene?.goView("전체", true);
  }

  function close(card) {
    clearTimeout(card._timer);
    card.classList.add("out");
    setTimeout(() => card.remove(), 250);
  }

  function show(e) {
    const t = eventText(e);
    const ok = t.cls === "ok";
    const who = e.kind === "parcel" ? "택배" : e.kind === "visitor" ? "방문자" : "알 수 없는 QR";
    const unit = e.unit ? ` · ${e.unit.dong}동 ${e.unit.ho}호` : "";
    const card = document.createElement("div");
    card.className = `pop ${ok ? "ok" : t.cls === "warn" ? "warn" : "no"}`;
    card.setAttribute("role", "status");
    card.innerHTML = `
      <div class="pop-hd"><span class="pop-from">관리사무소</span><span class="pop-pin">고정됨</span>
        <time>${esc(e.time.slice(0, 5))}</time>
        <button type="button" class="pop-x" aria-label="알림 닫기"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg></button></div>
      <div class="pop-bd"><span class="pop-sq ${esc(e.kind)}">${ICON[e.kind] || ICON.unknown}</span>
        <div><b>${esc(who + unit)}</b><span class="tag ${ok ? "ok" : t.cls === "warn" ? "warn" : "no"}">${esc(ok ? t.short : t.title)}</span>
        <small>${esc(e.lobby)}</small></div></div>
      <a class="pop-go" href="/present/office">관리사무소에서 보기</a>`;
    card.querySelector(".pop-x").addEventListener("click", (ev) => { ev.stopPropagation(); close(card); });
    card.querySelector(".pop-go").addEventListener("click", (ev) => ev.stopPropagation());
    card.addEventListener("click", () => {                      // 누르면 고정 / 다시 누르면 다시 사라지기 시작
      const pinned = card.classList.toggle("pinned");
      clearTimeout(card._timer);
      if (!pinned) card._timer = setTimeout(() => close(card), 4000);
    });
    card._timer = setTimeout(() => close(card), ok ? 6000 : 10000);
    mini ? mini.after(card) : box.prepend(card);
    let cards = [...box.querySelectorAll(".pop:not(.out)")];          // 새 카드가 위, 오래된 카드가 아래
    const max = mini ? MAX - 1 : MAX;                               // 3D 창이 있으면 카드는 2장까지 (화면 밖으로 안 넘치게)
    while (cards.length > max) {                                      // 넘치면 고정 안 된 오래된 것부터 닫는다
      const old = cards.slice().reverse().find((c) => !c.classList.contains("pinned")) || cards[cards.length - 1];
      close(old);
      cards = cards.filter((c) => c !== old);
    }
  }

  async function poll() {
    try {
      const data = await (await fetch("/api/live" + (lastId === null ? "" : `?since=${lastId}`), { cache: "no-store" })).json();
      live = data;
      if (scene) { scene.applyLobbies(data.lobbies); scene.applyUnits(data.units); }
      if (lastId !== null) data.events.filter((e) => !(skipDoor && e.door)).forEach((e) => { show(e); showScene(e); });   // 처음 열 때 지난 기록은 띄우지 않는다
      lastId = data.last_id;
    } catch (e) {}
  }
  poll();
  setInterval(poll, pollMs);
}
