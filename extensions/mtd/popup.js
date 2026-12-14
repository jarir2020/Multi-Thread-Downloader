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
