// MTD Bridge — popup: configure port + take-over, test the connection.
const DEFAULT_PORT = 55510;
const $ = (id) => document.getElementById(id);

function show(msg, ok) {
  const el = $("status");
  el.textContent = msg;
  el.className = ok ? "ok" : "err";
}

async function init() {
  const { mtdPort, mtdTakeover } = await chrome.storage.local.get(["mtdPort", "mtdTakeover"]);
  $("port").value = mtdPort || DEFAULT_PORT;
  $("takeover").checked = !!mtdTakeover;

  $("save").addEventListener("click", async () => {
    const v = parseInt($("port").value, 10) || DEFAULT_PORT;
    await chrome.storage.local.set({ mtdPort: v, mtdTakeover: $("takeover").checked });
    show("Saved — port " + v + ( $("takeover").checked ? " (take-over on)" : ""), true);
  });

  $("takeover").addEventListener("change", async () => {
    await chrome.storage.local.set({ mtdTakeover: $("takeover").checked });
    test(parseInt($("port").value, 10) || DEFAULT_PORT);
  });

  $("test").addEventListener("click", () => test(parseInt($("port").value, 10) || DEFAULT_PORT));

  async function health(port) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/health`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      return res.ok && !!data.ok;
    } catch (e) { return false; }
  }

  // --- Grab media stream on the active tab ---
  async function activeTab() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    return tab;
  }
  function capSet(msg, ok) {
    const el = $("capStatus");
    el.textContent = msg;
    el.className = ok ? "ok" : "err";
  }
  async function capture(cmd) {
    const tab = await activeTab();
    if (!tab || tab.id == null) { capSet("No tab to capture", false); return; }
    const port = parseInt($("port").value, 10) || DEFAULT_PORT;
    const alive = await health(port);
    if (!alive) { capSet("MTD not reachable — start it first", false); return; }
    const name = $("streamName").value.trim() || undefined;
    try {
      await chrome.tabs.sendMessage(tab.id, { __mtdcmd: true, cmd, name });
      capSet(cmd === "start"
        ? "Capturing — playback keeps running"
        : "Stopped — saving to MTD…", true);
    } catch (e) {
      capSet("Capture failed: " + (e && e.message || e), false);
    }
  }
  $("capStart").addEventListener("click", () => capture("start"));
  $("capStop").addEventListener("click", () => capture("stop"));

  async function test(port) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/health`, { cache: "no-store" });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        show("Bridge reachable — MTD is running on port " + port, true);
      } else {
        show("Unexpected response from the bridge", false);
      }
    } catch (e) {
      show("Cannot reach 127.0.0.1:" + port + " — is MTD open?", false);
    }
  }
}

init();
