// MTD Browser Bridge — runs in the page's ISOLATED world. It is the bridge
// between the MAIN-world page.js (which sees the media + hooks MSE) and the
// background service worker (which talks to MTD's local bridge).

(() => {
  const relay = (type) =>
    window.addEventListener(type, (e) => {
      chrome.runtime.sendMessage(
        { type, payload: e.detail },
        (err) => { /* SW may be asleep; drop, don't crash the page */
          if (err && console) console.warn("[MTD]", type, err.message);
        });
    });

  relay("__mtd_evt__");         // -> background: mtd-stream-start
  relay("__mtd_chunk__");       // -> background: mtd-stream-chunk
  relay("__mtd_stop_evt__");    // -> background: mtd-stream-end

  // Control commands from the popup:  content.js -> page.js via postMessage.
  chrome.runtime.onMessage.addListener((msg, _sender, sendResp) => {
    if (!msg || !msg.__mtdcmd) return;
    window.postMessage({ __mtd: "cmd", cmd: msg.cmd, name: msg.name }, "*");
    sendResp({ ok: true });
  });
})();
