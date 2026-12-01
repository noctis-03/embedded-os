// 시연 중에 폰·iPad·Pi 모니터 화면이 저절로 꺼지지 않게 한다 (Screen Wake Lock).
// https(또는 localhost)에서만 동작하고, 지원하지 않는 브라우저에서는 아무 일도 하지 않는다.
// 다른 앱에 갔다 오면 잠금이 풀리므로 화면이 다시 보일 때 다시 건다.
// iOS 사파리는 화면을 한 번 누른 뒤에야 허용하는 경우가 있어 터치할 때도 다시 시도한다.
(() => {
  if (!("wakeLock" in navigator)) return;
  let lock = null, asking = false;
  async function keep() {
    if (lock || asking || document.visibilityState !== "visible") return;
    asking = true;
    try {
      lock = await navigator.wakeLock.request("screen");
      lock.addEventListener("release", () => { lock = null; });
    } catch (e) { /* 배터리 절약 모드 등으로 거부되면 그냥 둔다 */ }
    asking = false;
  }
  keep();
  document.addEventListener("visibilitychange", keep);
  ["click", "touchend"].forEach((t) => document.addEventListener(t, keep, { passive: true }));
})();
