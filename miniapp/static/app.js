/* Musics Mini App — search, queue, playback, admin dashboard.
 * Talks to the same-origin /api/* endpoints with the Telegram initData
 * in the Authorization header. No build step, no framework.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const TMA = window.Telegram && window.Telegram.WebApp;
  const initData = (TMA && TMA.initData) || "";

  if (TMA) {
    try { TMA.ready(); TMA.expand(); } catch (_) {}
  }

  const state = {
    user: null,
    admin: false,
    maintenance: false,
    queue: [],       // [track] currently "loaded" for next/prev
    currentId: null, // currently loaded track id
    currentIndex: -1,
    history: [],
  };

  /* ---------- helpers ---------- */

  function formatTime(sec) {
    if (!isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return m + ":" + String(s).padStart(2, "0");
  }

  function trackId(track) { return String(track && track.id ? track.id : ""); }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function authHeaders(extra) {
    const h = { "Accept": "application/json" };
    if (initData) h["Authorization"] = "tma " + initData;
    return Object.assign(h, extra || {});
  }

  async function api(path, opts) {
    const res = await fetch(path, Object.assign({
      headers: authHeaders((opts && opts.headers) || {}),
      mode: "same-origin",
      credentials: "same-origin",
    }, opts || {}));
    let body = null;
    try { body = await res.json(); } catch (_) { body = null; }
    if (!res.ok) {
      const err = new Error((body && body.error) || ("HTTP " + res.status));
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function toast(message) {
    const old = $("toast-holder");
    if (old) old.remove();
    const el = document.createElement("div");
    el.id = "toast-holder";
    el.className = "toast";
    el.textContent = message;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3200);
  }

  /* ---------- init ---------- */

  async function bootstrap() {
    if (!initData) {
      showUnauthBanner();
      return;
    }
    try {
      const data = await api("api/bootstrap");
      state.user = data.user || null;
      state.admin = !!data.admin;
      state.maintenance = !!data.maintenance;
      state.history = data.history || [];
      renderUser(data.user);
      renderLibrary(state.history);
      if (state.admin) {
        $("tab-admin").hidden = false;
        if (window.location.hash === "#admin") switchTab("admin");
      }
    } catch (e) {
      showUnauthBanner();
      toast("Sign-in failed: " + e.message);
    }
  }

  function showUnauthBanner() {
    if (document.querySelector(".unauth-banner")) return;
    const banner = document.createElement("div");
    banner.className = "unauth-banner";
    banner.innerHTML = "<b>Open this page inside Telegram's Mini App</b> to sign in. "
      + "The bot token is required to authorize the embedded app.";
    document.body.prepend(banner);
  }

  function renderUser(user) {
    const chip = $("userchip");
    const base = user ? (user.username ? "@" + user.username : (user.first_name || "user")) : "";
    chip.textContent = base || "guest";
    chip.title = user ? ("id " + user.id) : "";
  }

  /* ---------- tabs ---------- */

  $$(".tab").forEach((tab) => tab.addEventListener("click", () => switchTab(tab.dataset.tab)));

  function switchTab(name) {
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + name));
    if (name === "admin") loadAdmin();
    try {
      const hash = name === "admin" ? "#admin" : "";
      if (history.replaceState) history.replaceState(null, "", hash + window.location.search);
    } catch (_) {}
  }

  /* ---------- tracks: rendering ---------- */

  function trackArt(t) {
    return t.cover || "";
  }

  function renderTrackRow(track, index, kind, queue) {
    const row = document.createElement("div");
    row.className = "track-row";
    row.dataset.id = trackId(track);

    const art = document.createElement("img");
    art.className = "track-art";
    const c = trackArt(track);
    if (c) {
      art.src = c;
      art.alt = track.title || "track";
      art.onerror = () => { art.classList.add("placeholder"); art.removeAttribute("src"); };
    } else {
      art.classList.add("placeholder");
      art.textContent = "♫";
    }

    const info = document.createElement("div");
    info.className = "track-info";
    const name = document.createElement("div");
    name.className = "track-name";
    name.textContent = track.title || "Untitled";
    const artist = document.createElement("div");
    artist.className = "track-artist";
    artist.textContent = track.artist || "Unknown artist";
    info.appendChild(name);
    info.appendChild(artist);

    const meta = document.createElement("div");
    meta.className = "track-meta";
    const dur = document.createElement("span");
    dur.className = "track-duration";
    dur.textContent = formatTime(track.duration || 0);
    meta.appendChild(dur);
    if (track.source === "youtube") {
      const badge = document.createElement("span");
      badge.className = "badge-yt";
      badge.textContent = "YT";
      meta.appendChild(badge);
    }
    const chip = document.createElement("button");
    chip.className = "play-chip";
    chip.title = "Play";
    chip.textContent = state.currentId === trackId(track) ? "⏸" : "▶";
    chip.setAttribute("aria-label", "Play " + (track.title || "track"));
    meta.appendChild(chip);

    row.appendChild(art);
    row.appendChild(info);
    row.appendChild(meta);

    row.addEventListener("click", () => playFromQueue(queue, index));
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      playFromQueue(queue, index);
    });
    return row;
  }

  function markCurrentRows() {
    $$(".track-row").forEach((row) => {
      const match = row.dataset.id === state.currentId;
      row.classList.toggle("playing", match);
      const chip = row.querySelector(".play-chip");
      if (chip) chip.textContent = match ? "⏸" : "▶";
    });
  }

  /* ---------- search ---------- */

  let searchTimer = null;

  function renderResults(tracks, query) {
    const box = $("results");
    box.innerHTML = "";
    state.queue = tracks.slice();
    if (!tracks.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.innerHTML = '<div class="big">🎵</div>No tracks found for <b>' + escapeHtml(query) + '</b>.<br>Try another search.';
      box.appendChild(empty);
      markCurrentRows();
      return;
    }
    tracks.forEach((t, i) => box.appendChild(renderTrackRow(t, i, "search", state.queue)));
    markCurrentRows();
  }

  async function doSearch(query) {
    const status = $("search-status");
    const box = $("results");
    status.textContent = "Searching…";
    box.innerHTML = '<div class="loading-shimmer">Searching SoundCloud and YouTube…</div>';
    try {
      const data = await api("api/search?q=" + encodeURIComponent(query) + "&limit=20");
      const tracks = data.tracks || [];
      state.queue = tracks.slice();
      status.textContent = tracks.length
        ? tracks.length + " track" + (tracks.length === 1 ? "" : "s") + " — tap a row to play"
        : "No tracks found";
      renderResults(tracks, query);
    } catch (e) {
      box.innerHTML = "";
      status.textContent = "";
      state.queue = [];
      if (e.status === 401 || e.status === 403) {
        toast("Sign-in failed — open this in Telegram");
      } else if (e.status === 400) {
        toast("Enter a song or artist name (min 2 characters)");
      } else {
        toast("Search failed: " + e.message);
      }
    }
  }

  $("searchbtn").addEventListener("click", () => {
    const q = $("searchinput").value.trim();
    if (!q) return;
    doSearch(q);
  });
  $("searchinput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const q = $("searchinput").value.trim();
      if (!q) return;
      doSearch(q);
    }
  });
  $("searchinput").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("searchinput").value.trim();
    if (q.length < 2) return;
    searchTimer = setTimeout(() => doSearch(q), 420);
  });

  /* ---------- library ---------- */

  function renderLibrary(tracks) {
    const box = $("library");
    const status = $("library-status");
    box.innerHTML = "";
    if (!tracks.length) {
      status.textContent = "";
      box.innerHTML = '<div class="empty-state"><div class="big">📚</div>No library yet.<br>Search for tracks and they will appear here.</div>';
      return;
    }
    status.textContent = tracks.length + " track" + (tracks.length === 1 ? "" : "s") + " recently used";
    const queue = tracks.slice();
    tracks.forEach((t, i) => box.appendChild(renderTrackRow(t, i, "library", queue)));
    markCurrentRows();
  }

  /* ---------- player ---------- */

  const audio = $("audio");
  const progress = $("progress");

  function setPlayerUI(track) {
    if (track && track.cover) {
      $("track-art").src = track.cover;
      $("track-art").alt = track.title || "";
    } else {
      $("track-art").removeAttribute("src");
      $("track-art").alt = "";
    }
    $("track-title").textContent = track ? (track.title || "Untitled") : "Nothing playing";
    $("track-artist").textContent = track ? (track.artist || "Unknown artist") : "Search for a track to start";
    $("time-current").textContent = "0:00";
    $("time-duration").textContent = "0:00";
    $("progressfill").style.width = "0%";
    $("progressthumb").style.left = "0%";
  }

  function playFromQueue(queue, index) {
    const track = queue && queue[index];
    if (!track) return;
    const tid = trackId(track);
    if (!tid) { toast("Track has no id"); return; }
    state.queue = queue;
    state.currentIndex = index;
    state.currentId = tid;
    setPlayerUI(track);
    audio.pause();
    audio.removeAttribute("src");
    if (audio._objectUrl) { URL.revokeObjectURL(audio._objectUrl); audio._objectUrl = null; }
    // The <audio> element can't send Telegram auth headers, so fetch the track
    // through the authenticated API and play it from a blob URL.
    toast("Loading audio…");
    fetch("api/tracks/" + encodeURIComponent(tid) + "/stream", {
      headers: authHeaders(),
      mode: "same-origin",
      credentials: "same-origin",
    })
      .then((res) => {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.blob();
      })
      .then((blob) => {
        if (audio._objectUrl) URL.revokeObjectURL(audio._objectUrl);
        audio._objectUrl = URL.createObjectURL(blob);
        audio.src = audio._objectUrl;
        return audio.play();
      })
      .then(() => { $("btn-play").textContent = "⏸"; })
      .catch(() => { $("btn-play").textContent = "▶"; toast("Track could not be loaded"); });
    markCurrentRows();
    // scroll the row into view so the user sees what is playing
    const rows = $$(".track-row");
    const row = rows.find((r) => r.dataset.id === tid);
    if (row) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function nextTrack() {
    if (!state.queue.length) return;
    const next = (state.currentIndex + 1) % state.queue.length;
    playFromQueue(state.queue, next);
  }

  function prevTrack() {
    if (!state.queue.length) return;
    if (audio.currentTime > 3) { audio.currentTime = 0; return; }
    const prev = (state.currentIndex - 1 + state.queue.length) % state.queue.length;
    playFromQueue(state.queue, prev);
  }

  $("btn-play").addEventListener("click", () => {
    if (!state.currentId) return;
    if (audio.paused) audio.play().catch(() => {});
    else audio.pause();
  });
  $("btn-next").addEventListener("click", nextTrack);
  $("btn-prev").addEventListener("click", prevTrack);

  audio.addEventListener("play", () => { $("btn-play").textContent = "⏸"; });
  audio.addEventListener("pause", () => { $("btn-play").textContent = "▶"; });
  audio.addEventListener("ended", () => {
    $("btn-play").textContent = "▶";
    nextTrack();
  });
  audio.addEventListener("timeupdate", () => {
    if (!isFinite(audio.duration) || audio.duration <= 0) return;
    const pct = (audio.currentTime / audio.duration) * 100;
    $("progressfill").style.width = pct + "%";
    $("progressthumb").style.left = pct + "%";
    $("time-current").textContent = formatTime(audio.currentTime);
    $("time-duration").textContent = formatTime(audio.duration);
  });
  audio.addEventListener("loadedmetadata", () => {
    if (isFinite(audio.duration) && audio.duration > 0) {
      $("time-duration").textContent = formatTime(audio.duration);
    }
  });
  audio.addEventListener("error", () => {
    $("btn-play").textContent = "▶";
    toast("Track could not be loaded");
  });

  /* seek bar */
  let dragging = false;

  function seekTo(clientX) {
    if (!isFinite(audio.duration) || !audio.duration) return;
    const rect = progress.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    audio.currentTime = ratio * audio.duration;
  }
  progress.addEventListener("pointerdown", (e) => {
    dragging = true; progress.classList.add("dragging"); seekTo(e.clientX);
  });
  window.addEventListener("pointermove", (e) => { if (dragging) seekTo(e.clientX); });
  window.addEventListener("pointerup", () => { dragging = false; progress.classList.remove("dragging"); });

  /* ---------- admin dashboard ---------- */

  function fmtBytes(n) {
    if (!n) return "—";
    const u = ["B", "KB", "MB", "GB"];
    let i = 0, v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return v.toFixed(v < 10 ? 1 : 0) + " " + u[i];
  }

  function fmtUptime(sec) {
    if (!isFinite(sec) || sec < 0) return "—";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = Math.floor(sec % 60);
    return h > 0 ? h + "h " + m + "m" : m > 0 ? m + "m " + s + "s" : s + "s";
  }

  function statCard(label, value, sub) {
    const el = document.createElement("div");
    el.className = "admin-stat";
    const l = document.createElement("div"); l.className = "stat-label"; l.textContent = label;
    const v = document.createElement("div"); v.className = "stat-value"; v.textContent = value;
    const s = document.createElement("div"); s.className = "stat-sub"; s.textContent = sub || "";
    el.appendChild(l); el.appendChild(v); el.appendChild(s);
    return el;
  }

  async function loadAdmin() {
    if (!state.admin) return;
    const container = $("admin-status");
    try {
      const data = await api("api/admin/status");
      const s = data.status || {};
      const mem = s.memory || {};
      container.innerHTML = "";
      container.appendChild(statCard("Uptime", fmtUptime(s.uptime_seconds), "running"));
      container.appendChild(statCard("CPU", s.cpu_percent != null ? s.cpu_percent.toFixed(1) + "%" : "—", (s.threads || 0) + " threads"));
      container.appendChild(statCard("Memory", mem.percent != null ? mem.percent + "%" : "—", fmtBytes(mem.used) + " used"));
      container.appendChild(statCard("Active jobs", s.active_jobs && s.active_jobs.current != null ? String(s.active_jobs.current) : "—", s.active_jobs ? "peak " + s.active_jobs.peak : ""));
      container.appendChild(statCard("Searches", String(s.searches_total || 0), "total searches"));
      container.appendChild(statCard("Downloads", String((s.tracks_downloaded || 0) + (s.media_downloaded || 0)), "tracks + media"));
      container.appendChild(statCard("Errors", String(s.errors_total || 0), (s.errors_per_minute || 0) + "/min, " + (s.errors_last_hour || 0) + " in the last hour"));
      container.appendChild(statCard("Users", String(data.users || 0), "known users"));
      container.appendChild(statCard("Cache", String((data.cache && (data.cache.entries != null ? data.cache.entries : data.cache.total)) || 0), "entries"));
      container.appendChild(statCard("Bot", "@" + (data.bot_username || "—"), data.maintenance ? "MAINTENANCE ON" : "live"));
      state.maintenance = !!data.maintenance;
      const btn = $("maintenance-toggle");
      btn.textContent = data.maintenance ? "Disable maintenance" : "Enable maintenance";
      btn.classList.toggle("danger", !data.maintenance);
      btn.classList.toggle("ghost", !!data.maintenance);
    } catch (e) {
      container.innerHTML = '<div class="empty-state"><div class="big">⚠️</div>Admin status unavailable</div>';
    }
    loadLogs();
  }

  async function loadLogs() {
    try {
      const data = await api("api/admin/logs?n=80");
      $("loglist").textContent = (data.logs || []).join("\n") || "(no logs yet)";
    } catch (e) {
      $("loglist").textContent = "(logs unavailable)";
    }
  }

  $("maintenance-toggle").addEventListener("click", async () => {
    const newEnabled = !state.maintenance;
    try {
      const res = await api("api/admin/maintenance", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: newEnabled }),
      });
      state.maintenance = !!res.maintenance;
      toast(res.maintenance ? "Maintenance ON — the bot will reply with a hold message" : "Maintenance OFF — back to normal");
      loadAdmin();
    } catch (e) { toast("Failed: " + e.message); }
  });

  $("broadcast-send").addEventListener("click", async () => {
    const text = $("broadcast-text").value.trim();
    if (!text) { toast("Write a message first"); return; }
    const note = $("broadcast-note");
    note.textContent = "Sending…";
    try {
      const res = await api("api/admin/broadcast", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      const r = res.result || {};
      note.textContent = "Delivered to " + (r.sent || 0) + " user(s)" + (r.failed ? " · " + r.failed + " failed" : "");
      toast("Broadcast sent");
    } catch (e) {
      note.textContent = "Failed: " + e.message;
    }
  });

  $("cache-search-clear").addEventListener("click", async () => {
    try {
      await api("api/admin/cache/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope: "search" }),
      });
      toast("Search cache cleared");
      loadAdmin();
    } catch (e) { toast("Failed: " + e.message); }
  });

  $("cache-all-clear").addEventListener("click", async () => {
    if (!confirm("Clear ALL cache entries (including track file_ids)? Tracks must be re-uploaded.")) return;
    try {
      await api("api/admin/cache/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope: "all", confirm: "all" }),
      });
      toast("Cache cleared");
      loadAdmin();
    } catch (e) { toast("Failed: " + e.message); }
  });

  /* ---------- boot ---------- */

  bootstrap();

  setInterval(() => {
    if (state.admin && $("view-admin").classList.contains("active")) loadAdmin();
  }, 5000);
})();
