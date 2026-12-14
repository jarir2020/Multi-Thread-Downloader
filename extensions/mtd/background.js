// MTD Browser Bridge — background service worker.
//  1. Right-click a link -> "Download with MTD"  (explicit hand-off)
//  2. Optionally TAKE OVER the browser's own downloads: when enabled, a
//     download the browser would save is cancelled and handed to MTD
//     (only while MTD's local bridge is reachable — otherwise the browser
//     keeps the download, so nothing is ever lost).

const DEFAULT_PORT = 55510;
let bridgeState = { ok: false, ts: 0 };   // cached health of the MTD bridge

async function getPort() {
  const { mtdPort } = await chrome.storage.local.get("mtdPort");
  return mtdPort || DEFAULT_PORT;
}

async function bridgeAlive(port) {
  if (bridgeState.ok && Date.now() - bridgeState.ts < 5000) return true;
  try {
    const r = await fetch(`http://127.0.0.1:${port}/health`, { cache: "no-store" });
    const j = await r.json();
    bridgeState = { ok: r.ok && !!j.ok, ts: Date.now() };
  } catch (e) {
    bridgeState = { ok: false, ts: Date.now() };
  }
  return bridgeState.ok;
}

async function sendToMtd(payload) {
  const port = await getPort();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/download`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: payload.url,
        filename: payload.filename || undefined,
        connections: 8,
        limit_kbps: 0,
      }),
    });
    console.log("[MTD] bridge response", res.status, await res.json().catch(() => ({})));
  } catch (e) {
    console.warn("[MTD] bridge unreachable at 127.0.0.1:" + port, e);
  }
}

// --- 1. explicit: right-click -> Download with MTD ---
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

// --- 2. take over the browser's own downloads ---
chrome.downloads.onCreated.addListener(async (item) => {
  const { mtdTakeover } = await chrome.storage.local.get("mtdTakeover");
  if (!mtdTakeover) return;
  if (!/^https?:$/.test(new URL(item.url).protocol.slice(0, -1))) return; // skip blob:/data:
  if (item.state !== "in_progress") return;
  const port = await getPort();
  if (!(await bridgeAlive(port))) return;   // MTD not running: keep the browser's download
  chrome.downloads.cancel(item.id);          // stop the browser's copy
  sendToMtd({ url: item.url, filename: item.filename ? item.filename.split("/").pop() : undefined });
});
