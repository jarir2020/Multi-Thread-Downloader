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

// --- stream capture (MSE / HLS) ---
// page.js (MAIN) observes the playing media; content.js relays it here. We
// POST the bytes to MTD's /stream/* endpoints so MTD assembles a file while
// the browser keeps playing. Nothing below ever touches the page's playback.

const hlsJobs = new Map();   // id -> {cancelled, finished, controller}

function bytesToBase64(ab) {
  const u8 = new Uint8Array(ab);
  let s = "";
  const CH = 0x8000;
  for (let i = 0; i < u8.length; i += CH)
    s += String.fromCharCode.apply(null, u8.subarray(i, i + CH));
  return btoa(s);
}

async function sendStream(op, payload) {
  const port = await getPort();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/stream/${op}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) console.warn("[MTD] /stream/" + op, res.status, j);
  } catch (e) {
    console.warn("[MTD] /stream/" + op + " failed", e);
  }
}

// Fetch an m3u8 media playlist, resolving a master playlist to its
// highest-bandwidth variant so we pull the best stream.
async function resolveMediaPlaylist(url, signal) {
  let text = await (await fetch(url, { signal })).text();
  if (/#EXT-X-STREAM-INF/i.test(text)) {
    const lines = text.split(/\r?\n/);
    let best = null;
    for (let i = 0; i < lines.length; i++) {
      const bw = lines[i].match(/BANDWIDTH=(\d+)/);
      const uri = (lines[i + 1] || "").trim();
      if (bw && uri && !uri.startsWith("#") && /\.m3u8/i.test(uri)) {
        const b = +bw[1];
        if (!best || b > best.b) best = { b, uri };
      }
    }
    if (best) text = await (await fetch(new URL(best.uri, url).href, { signal })).text();
  }
  return text;
}

// Sequentially fetch every segment of a media playlist and stream it to MTD.
async function captureHls(id, name, playlistUrl) {
  const job = { cancelled: false, finished: false, controller: new AbortController() };
  hlsJobs.set(id, job);
  await sendStream("start", { id, name, kind: "hls", seg_ext: ".ts" });
  try {
    const text = await resolveMediaPlaylist(playlistUrl, job.controller.signal);
    await sendStream("playlist", { id, text });
    const segs = text.split(/\r?\n/).map((l) => l.trim())
                     .filter((l) => l && !l.startsWith("#"));
    let seq = 0;
    for (const s of segs) {
      if (job.cancelled || job.controller.signal.aborted) break;
      const abs = new URL(s, playlistUrl).href;
      const ab = await (await fetch(abs, { signal: job.controller.signal }))
                   .arrayBuffer();
      if (job.cancelled || job.controller.signal.aborted) break;
      await sendStream("chunk", { id, seq: seq++, data: bytesToBase64(ab) });
    }
    if (!job.finished) { job.finished = true; await sendStream("end", { id, ext: "mp4" }); }
  } catch (e) {
    if (!job.finished) { job.finished = true; await sendStream("end", { id }); }
  }
  hlsJobs.delete(id);
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResp) => {
  (async () => {
    if (msg && msg.type === "mtd-stream-start") {
      const p = msg.payload || {};
      if (p.kind === "direct") { sendToMtd({ url: p.url }); return; }
      if (p.kind === "hls" && p.url) await captureHls(p.id, p.name, p.url);
      // 'mse' (and any kind): open the stream job so chunks have a home;
      // the page keeps feeding them via mtd-stream-chunk.
      await sendStream("start", { id: p.id, name: p.name || p.id,
                                  kind: p.kind || "mse", seg_ext: null });
      return;
    }
    if (msg && msg.type === "mtd-stream-chunk") {
      const p = msg.payload || {};
      await sendStream("chunk", { id: p.id, seq: p.seq || 0, data: p.data64 || "" });
      return;
    }
    if (msg && msg.type === "mtd-stream-end") {
      const p = msg.payload || {};
      const job = hlsJobs.get(p.id);
      if (job) {                 // user stopped an in-flight HLS capture
        job.cancelled = true;
        job.controller.abort();
        if (!job.finished) { job.finished = true; await sendStream("end", { id: p.id }); }
      } else {
        await sendStream("end", { id: p.id, ext: p.ext || null });
      }
      return;
    }
    if (msg && msg.type === "mtd-capture") {
      // relay a start/stop control command to a specific tab's content script
      if (msg.tabId != null) await chrome.tabs.sendMessage(msg.tabId, { __mtdcmd: true, cmd: msg.cmd, name: msg.name });
      return;
    }
  })().catch((e) => console.warn("[MTD]", e));
  sendResp({ ok: true });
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
