// MTD Browser Bridge — runs in the page's MAIN world ("world":"MAIN").
//
// It watches the media the page is *already playing* and, on request,
// captures it so MTD can save a copy — without ever pausing, muting or
// otherwise interfering with the page's own playback:
//
//   * MSE  (MediaSource, what hls.js / dash.js / Shaka feed into <video>):
//          we hook SourceBuffer.prototype.appendBuffer and relay each chunk
//          the page appends. The page keeps playing exactly as before; the
//          hook only *observes* the bytes.
//   * HLS  (a .m3u8 the page streams): we just report the playlist URL; the
//          background service worker fetches the playlist + segments and
//          POSTs them, so the page never re-plays or stalls.
//   * direct (a plain http(s) media file the browser would download itself):
//          we report the URL and let MTD's normal multi-thread download take
//          it (no stream job needed).
//
// Messaging across the two JS worlds of one frame:
//   content.js (ISOLATED) -> page.js (MAIN):  window.postMessage({__mtd:'cmd',...})
//   page.js (MAIN) -> content.js (ISOLATED):  window.dispatchEvent(CustomEvent)

(() => {
  if (window.__mtdCap) return;               // already injected on this frame

  const st = {
    id: "mtd-" + location.host.replace(/[^a-z0-9]/gi, "") + "-" + Date.now(),
    kind: null,                              // 'mse' | 'hls' | 'direct' | 'none'
    active: false,
    seq: 0,
    hooked: false,
    name: null,
  };
  window.__mtdCap = st;

  const emit = (type, detail) =>
    window.dispatchEvent(new CustomEvent(type, { detail }));

  // ArrayBuffer / TypedArray -> base64 (chunked so large buffers are fine).
  function toBase64(buf) {
    const u8 = buf instanceof Uint8Array
      ? new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength)
      : new Uint8Array(buf);
    let s = "";
    const CH = 0x8000;
    for (let i = 0; i < u8.length; i += CH)
      s += String.fromCharCode.apply(null, u8.subarray(i, i + CH));
    return btoa(s);
  }

  function chunkBytes(data) {
    if (data instanceof ArrayBuffer || data instanceof Uint8Array ||
        data instanceof ArrayBufferView) {
      return toBase64(data);
    }
    if (typeof Blob !== "undefined" && data instanceof Blob) {
      // read async; keep ordering by reserving the seq up front
      const myseq = st.seq++;
      data.arrayBuffer().then((ab) => {
        if (st.active && st.kind === "mse")
          emit("__mtd_chunk__", { id: st.id, seq: myseq, data64: toBase64(ab) });
      }).catch(() => {});
      return null;
    }
    return null;
  }

  function hookMse() {
    if (st.hooked || typeof SourceBuffer === "undefined") return;
    st.hooked = true;
    const orig = SourceBuffer.prototype.appendBuffer;
    SourceBuffer.prototype.appendBuffer = function (data) {
      if (st.active && st.kind === "mse") {          // observe, never break
        try {
          const b64 = chunkBytes(data);
          if (b64) emit("__mtd_chunk__",
                       { id: st.id, seq: st.seq++, data64: b64 });
        } catch (e) { /* capture must never crash the page */ }
      }
      return orig.call(this, data);
    };
  }

  function mediaKindOf(el) {
    const src = el.currentSrc || el.src || "";
    const low = src.toLowerCase();
    if (/\.m3u8(\?|$)/.test(low)) return "hls";
    if (src.indexOf("blob:") === 0) return "mse";
    if (/^(https?:)/.test(src) &&
        /\.(mp4|m4v|webm|mkv|mov|avi|ts|mp3|m4a|flac|aac|wav|ogg)(\?|$)/.test(low))
      return "direct";
    return null;
  }

  function findMedia() {
    const els = Array.from(document.querySelectorAll("video, audio"));
    for (const el of els) {
      const k = mediaKindOf(el);
      if (k) return { el, kind: k, url: el.currentSrc || el.src };
    }
    return null;
  }

  function start(name) {
    st.name = name;
    const m = findMedia();
    if (!m) { st.kind = "none"; st.active = false;
      emit("__mtd_evt__", { id: st.id, kind: "none", name });
      return; }
    st.kind = m.kind;
    if (m.kind === "mse") { hookMse(); st.seq = 0; st.active = true; }
    else if (m.kind === "hls") { st.active = true; }   // background fetches
    else { st.active = true; }                          // direct: report URL
    emit("__mtd_evt__",
         { id: st.id, kind: st.kind, url: m.url, name });
  }

  function stop() {
    st.active = false;
    emit("__mtd_stop_evt__", { id: st.id, ext: null });
  }

  window.addEventListener("message", (e) => {
    if (e.source !== window) return;
    const d = e.data;
    if (!d || d.__mtd !== "cmd") return;
    if (d.cmd === "start") start(d.name || null);
    else if (d.cmd === "stop") stop();
  });
})();
