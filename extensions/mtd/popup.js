// MTD Bridge — popup: configure the port and test the connection.
const DEFAULT_PORT = 55510;
const $ = (id) => document.getElementById(id);

function show(msg, ok) {
  const el = $("status");
  el.textContent = msg;
  el.className = ok ? "ok" : "err";
}

async function init() {
  const { mtdPort } = await chrome.storage.local.get("mtdPort");
  $("port").value = mtdPort || DEFAULT_PORT;

  $("save").addEventListener("click", async () => {
    const v = parseInt($("port").value, 10) || DEFAULT_PORT;
    await chrome.storage.local.set({ mtdPort: v });
    show("Saved port " + v, true);
  });

  $("test").addEventListener("click", async () => {
    const port = parseInt($("port").value, 10) || DEFAULT_PORT;
    try {
      const res = await fetch(`http://127.0.0.1:${port}/health`);
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        show("Bridge reachable — MTD is running on port " + port, true);
      } else {
        show("Unexpected response", false);
      }
    } catch (e) {
      show("Cannot reach 127.0.0.1:" + port + " — is MTD open?", false);
    }
  });
}

init();
