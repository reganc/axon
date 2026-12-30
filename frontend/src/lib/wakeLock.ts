/** Keep the screen on, so a tablet on the counter goes on listening for "Hey
 *  Jarvis". The browser drops the lock whenever the page is hidden, hence the retry.
 *  Returns a function that lets the screen sleep again. */
export function keepAwake(): () => void {
  let lock: WakeLockSentinel | null = null;
  let done = false;
  const take = async () => {
    if (done || document.visibilityState !== "visible" || !navigator.wakeLock) return;
    try {
      const got = await navigator.wakeLock.request("screen");
      if (done) void got.release();
      else lock = got;
    } catch {
      /* low battery or not allowed: the screen just sleeps as usual */
    }
  };
  document.addEventListener("visibilitychange", take);
  void take();
  return () => {
    done = true;
    document.removeEventListener("visibilitychange", take);
    void lock?.release();
  };
}
