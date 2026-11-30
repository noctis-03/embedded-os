// 단지 서버의 /api/live 를 1초마다 읽어 3D 장면과 사건 목록에 반영한다.
import { eventText, esc } from "/static/scene3d.js";

export function addFeed(feed, events, animate, scene) {
  if (events.length && feed.querySelector("p")) feed.innerHTML = "";
  events.forEach((e) => {
    const t = eventText(e);
    const color = { ok: "#12805C", no: "#B42318", warn: "#B45309" }[t.cls];
    const div = document.createElement("div");
    div.className = "ev" + (animate ? " new" : "");
    div.innerHTML = `<span class="dot" style="background:${color}"></span>
      <span><b>${esc(t.title)}</b><small>${esc(e.time)} · ${esc(e.lobby)}</small></span>`;
    feed.prepend(div);
    if (animate && scene) scene.playEvent(e);
  });
  while (feed.children.length > 40) feed.lastChild.remove();
}

/** onData(data): 매번 받은 상태 / onFail(): 연속 3번 실패 */
export function startLive(scene, { feed, onData, onFail }) {
  let lastId = null;
  let failures = 0;
  async function poll() {
    try {
      const res = await fetch("/api/live" + (lastId === null ? "" : `?since=${lastId}`), { cache: "no-store" });
      const data = await res.json();
      if (feed) addFeed(feed, data.events, lastId !== null, scene);
      else if (lastId !== null && scene) data.events.forEach((e) => scene.playEvent(e));
      lastId = data.last_id;
      if (scene) {
        scene.applyLobbies(data.lobbies);
        scene.applyUnits(data.units);
      }
      failures = 0;
      onData?.(data);
    } catch (e) {
      if (++failures > 2) onFail?.();
    }
  }
  poll();
  return setInterval(poll, 1000);
}
