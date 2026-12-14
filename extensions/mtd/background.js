// MTD Browser Bridge — background service worker.
// Right-click a link -> "Download with MTD" -> POST the URL to the local app.

const DEFAULT_PORT = 55510;

async function getPort() {
  const { mtdPort } = await chrome.storage.local.get("mtdPort");
  return mtdPort || DEFAULT_PORT;
}

async function sendToMtd(payload) {
  const port = await getPort();
  const url = `http://127.0.0.1:${port}/download`;
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: payload.url,
        connections: 8,
        limit_kbps: 0,
      }),
    });
    const data = await res.json().catch(() => ({}));
    // Best-effort: the app shows the row; surface a console trace for debugging.
    console.log("[MTD] bridge response", res.status, data);
  } catch (e) {
    console.warn("[MTD] bridge unreachable at 127.0.0.1:" + port, e);
  }
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "mtd-link",
    title: "Download with MTD",
    contexts: ["link"],
  });
});

chrome.contextMenus.onClicked.addListener((info) => {
  if (info.menuItemId === "mtd-link" && info.linkUrl) {
    sendToMtd({ url: info.linkUrl });
  }
});
