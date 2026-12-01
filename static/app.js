/* LyricSync Studio — Client Controller
 * Handles drag-and-drop upload, live 1:1 bottom subtitle preview,
 * SSE real-time sync/render progress, and cue timeline editing.
 */

(() => {
  "use strict";

  const state = {
    projectId: null,
    videoInfo: null,
    originalVideoUrl: null,
    renderedVideoUrl: null,
    viewingRendered: false,
    mode: "auto", // "auto" | "align"
    cues: [],
    selectedCueIndex: -1,
    activeCueIndex: -1,
    systemInfo: null,
    style: {
      font_name: "",
      font_size: 54,
      bold: true,
      text_color: "#ffffff",
      outline_color: "#0a0c10",
      outline_width: 3.0,
      shadow_depth: 1.5,
      margin_v: 64,
      margin_h: 48,
      box_enabled: false,
      box_opacity: 0.58,
      fade_ms: 120,
      max_chars_per_line: 32,
    },
    busy: false,
    syncEventSource: null,
    renderEventSource: null,
    elapsedTimer: null,
  };

  const STYLE_PRESETS = {
    classic: {
      font_size: 54,
      margin_v: 64,
      outline_width: 3.0,
      shadow_depth: 1.5,
      text_color: "#ffffff",
      outline_color: "#0a0c10",
      bold: true,
      box_enabled: false,
      fade_ms: 120,
    },
    cinema: {
      font_size: 46,
      margin_v: 52,
      outline_width: 1.5,
      shadow_depth: 2.0,
      text_color: "#f5f5f2",
      outline_color: "#111216",
      bold: false,
      box_enabled: false,
      fade_ms: 160,
    },
    box: {
      font_size: 50,
      margin_v: 60,
      outline_width: 2.5,
      shadow_depth: 0.0,
      text_color: "#ffffff",
      outline_color: "#000000",
      bold: true,
      box_enabled: true,
      box_opacity: 0.62,
      fade_ms: 100,
    },
    warm: {
      font_size: 54,
      margin_v: 64,
      outline_width: 3.5,
      shadow_depth: 1.5,
      text_color: "#ffe89e",
      outline_color: "#14100a",
      bold: true,
      box_enabled: false,
      fade_ms: 120,
    },
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  const el = {
    hwDot: $("hwDot"),
    hwLabel: $("hwLabel"),
    btnShortcuts: $("btnShortcuts"),
    btnCloseShortcuts: $("btnCloseShortcuts"),
    shortcutsDialog: $("shortcutsDialog"),
    btnResetProject: $("btnResetProject"),

    dropzone: $("dropzone"),
    videoFileInput: $("videoFileInput"),
    btnPickVideo: $("btnPickVideo"),
    playerFrame: $("playerFrame"),
    videoPlayer: $("videoPlayer"),
    subtitleStage: $("subtitleStage"),
    subtitleOverlay: $("subtitleOverlay"),
    renderedPreviewBadge: $("renderedPreviewBadge"),
    btnBackToEditPreview: $("btnBackToEditPreview"),
    metaFilename: $("metaFilename"),
    metaSpecs: $("metaSpecs"),
    playheadTimecode: $("playheadTimecode"),

    cueCountBadge: $("cueCountBadge"),
    chkAutoScroll: $("chkAutoScroll"),
    btnAddCue: $("btnAddCue"),
    btnExportSrt: $("btnExportSrt"),
    btnExportAss: $("btnExportAss"),
    btnExportLrc: $("btnExportLrc"),
    cueList: $("cueList"),
    cueEmpty: $("cueEmpty"),

    tabBtnSync: $("tabBtnSync"),
    tabBtnStyle: $("tabBtnStyle"),
    panelSync: $("panelSync"),
    panelStyle: $("panelStyle"),

    btnModeAuto: $("btnModeAuto"),
    btnModeAlign: $("btnModeAlign"),
    lyricsInputBlock: $("lyricsInputBlock"),
    lyricsTextarea: $("lyricsTextarea"),
    lyricsLineCounter: $("lyricsLineCounter"),
    btnLoadLyricsFile: $("btnLoadLyricsFile"),
    lyricsFileInput: $("lyricsFileInput"),
    chkStripTags: $("chkStripTags"),
    btnImportLrcDirect: $("btnImportLrcDirect"),

    selectModel: $("selectModel"),
    selectLanguage: $("selectLanguage"),
    chkVocalSep: $("chkVocalSep"),
    refineOptionRow: $("refineOptionRow"),
    chkRefine: $("chkRefine"),

    btnStartSync: $("btnStartSync"),
    syncProgressCard: $("syncProgressCard"),
    syncProgressMsg: $("syncProgressMsg"),
    syncProgressPct: $("syncProgressPct"),
    syncProgressFill: $("syncProgressFill"),
    syncStageDetail: $("syncStageDetail"),
    syncElapsed: $("syncElapsed"),
    syncBanner: $("syncBanner"),

    selectFont: $("selectFont"),
    rangeFontSize: $("rangeFontSize"),
    valFontSize: $("valFontSize"),
    rangeMarginV: $("rangeMarginV"),
    valMarginV: $("valMarginV"),
    rangeOutline: $("rangeOutline"),
    valOutline: $("valOutline"),
    colorText: $("colorText"),
    colorOutline: $("colorOutline"),
    chkBold: $("chkBold"),
    chkBoxBg: $("chkBoxBg"),
    boxOpacityRow: $("boxOpacityRow"),
    rangeBoxOpacity: $("rangeBoxOpacity"),
    valBoxOpacity: $("valBoxOpacity"),
    chkFade: $("chkFade"),

    selectQuality: $("selectQuality"),
    chkHwEncode: $("chkHwEncode"),
    hwEncoderLabel: $("hwEncoderLabel"),
    btnRenderVideo: $("btnRenderVideo"),
    renderProgressCard: $("renderProgressCard"),
    renderProgressMsg: $("renderProgressMsg"),
    renderProgressPct: $("renderProgressPct"),
    renderProgressFill: $("renderProgressFill"),
    downloadBox: $("downloadBox"),
    downloadTitle: $("downloadTitle"),
    downloadMeta: $("downloadMeta"),
    linkDownloadMp4: $("linkDownloadMp4"),
    btnPreviewRendered: $("btnPreviewRendered"),
    renderBanner: $("renderBanner"),
  };

  // Formatting utilities
  function formatTime(sec) {
    const clamped = Math.max(0, Number(sec) || 0);
    const totalCs = Math.round(clamped * 100);
    const cs = totalCs % 100;
    const totalS = Math.floor(totalCs / 100);
    const s = totalS % 60;
    const m = Math.floor(totalS / 60);
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${String(cs).padStart(2, "0")}`;
  }

  function parseTime(str) {
    const raw = String(str || "").trim();
    if (!raw) return 0;
    if (/^\d+(\.\d+)?$/.test(raw)) return Math.max(0, parseFloat(raw));
    const parts = raw.split(":").map((p) => parseFloat(p));
    if (parts.some((n) => Number.isNaN(n))) return 0;
    if (parts.length === 2) return Math.max(0, parts[0] * 60 + parts[1]);
    if (parts.length === 3) return Math.max(0, parts[0] * 3600 + parts[1] * 60 + parts[2]);
    return 0;
  }

  function formatBytes(bytes) {
    if (!bytes) return "";
    const mb = bytes / (1024 * 1024);
    return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(bytes / 1024).toFixed(0)} KB`;
  }

  function showBanner(bannerEl, msg, type = "info") {
    if (!msg) {
      bannerEl.classList.add("hidden");
      bannerEl.textContent = "";
      return;
    }
    bannerEl.textContent = msg;
    bannerEl.className = `notice-banner ${type}`;
  }

  // System discovery
  async function loadSystemInfo() {
    try {
      const res = await fetch("/api/system");
      if (!res.ok) throw new Error("시스템 정보 조회 실패");
      const info = await res.json();
      state.systemInfo = info;

      const hw = info.hardware;
      const vramTxt = hw.vram_gb ? ` ${hw.vram_gb}GB` : "";
      el.hwLabel.textContent = `${hw.device_name}${vramTxt} · ${hw.compute_type}`;
      el.hwDot.className = `status-dot ${hw.ffmpeg_available ? "ok" : "err"}`;

      // Apply recommended Whisper model
      if (hw.recommended_model) {
        el.selectModel.value = hw.recommended_model;
      }

      if (!hw.demucs_available) {
        el.chkVocalSep.checked = false;
        el.chkVocalSep.disabled = true;
      }

      if (hw.ffmpeg_hw_encoders && hw.ffmpeg_hw_encoders.length > 0) {
        el.hwEncoderLabel.textContent = hw.ffmpeg_hw_encoders[0];
      } else {
        el.hwEncoderLabel.textContent = "libx264 (CPU)";
        el.chkHwEncode.checked = false;
      }

      // Populate Korean-prioritized system fonts
      el.selectFont.innerHTML = "";
      (info.fonts || ["Noto Sans CJK KR"]).forEach((fontName) => {
        const opt = document.createElement("option");
        opt.value = fontName;
        opt.textContent = fontName;
        el.selectFont.appendChild(opt);
      });
      state.style.font_name = info.default_font || el.selectFont.value;
      el.selectFont.value = state.style.font_name;
      applySubtitlePreviewStyle();
    } catch (err) {
      el.hwLabel.textContent = "로컬 서버 연결 오류";
      el.hwDot.className = "status-dot err";
    }
  }

  // Tabs & Modes
  function switchTab(tab) {
    const isSync = tab === "sync";
    el.tabBtnSync.classList.toggle("active", isSync);
    el.tabBtnSync.setAttribute("aria-selected", String(isSync));
    el.tabBtnStyle.classList.toggle("active", !isSync);
    el.tabBtnStyle.setAttribute("aria-selected", String(!isSync));
    el.panelSync.classList.toggle("hidden", !isSync);
    el.panelStyle.classList.toggle("hidden", isSync);
  }

  function setMode(mode) {
    state.mode = mode;
    const isAlign = mode === "align";
    el.btnModeAuto.classList.toggle("active", !isAlign);
    el.btnModeAuto.setAttribute("aria-checked", String(!isAlign));
    el.btnModeAlign.classList.toggle("active", isAlign);
    el.btnModeAlign.setAttribute("aria-checked", String(isAlign));
    el.lyricsInputBlock.classList.toggle("hidden", !isAlign);
    el.refineOptionRow.classList.toggle("hidden", !isAlign);
    updateActionButtons();
  }

  function updateLyricsCounter() {
    const raw = el.lyricsTextarea.value;
    const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
    el.lyricsLineCounter.textContent = `${lines.length}줄`;
    const hasLrc = /\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]/.test(raw);
    el.btnImportLrcDirect.classList.toggle("hidden", !hasLrc);
    updateActionButtons();
  }

  function updateActionButtons() {
    const hasVideo = Boolean(state.projectId);
    const hasCues = state.cues.length > 0;
    const alignReady = state.mode === "auto" || el.lyricsTextarea.value.trim().length > 0;

    el.btnStartSync.disabled = state.busy || !hasVideo || !alignReady;
    el.btnRenderVideo.disabled = state.busy || !hasVideo || !hasCues;
    el.btnExportSrt.disabled = !hasCues;
    el.btnExportAss.disabled = !hasCues;
    el.btnExportLrc.disabled = !hasCues;
  }

  // Video Upload
  async function uploadVideoFile(file) {
    if (!file) return;
    state.busy = true;
    updateActionButtons();
    showBanner(el.syncBanner, "영상 파일을 불러오는 중...", "info");

    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/projects/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "업로드 실패");

      state.projectId = data.project_id;
      state.videoInfo = data.video_info;
      state.originalVideoUrl = data.video_url;
      state.renderedVideoUrl = null;
      state.viewingRendered = false;
      state.cues = [];
      state.selectedCueIndex = -1;
      state.activeCueIndex = -1;

      el.dropzone.classList.add("hidden");
      el.playerFrame.classList.remove("hidden");
      el.renderedPreviewBadge.classList.add("hidden");
      el.downloadBox.classList.add("hidden");
      el.videoPlayer.src = data.video_url;
      el.videoPlayer.load();

      el.metaFilename.textContent = data.filename;
      const vi = data.video_info;
      el.metaSpecs.textContent = `${vi.width}×${vi.height} · ${formatTime(vi.duration)} · ${vi.audio_codec || "no-audio"} · ${formatBytes(vi.file_size)}`;

      renderCueList();
      showBanner(el.syncBanner, "영상이 준비되었습니다. 모드를 선택하고 가사 싱크 분석을 시작하세요.", "success");
    } catch (err) {
      showBanner(el.syncBanner, `업로드 오류: ${err.message}`, "error");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  // Exact Video Content Rect Geometry for 1:1 Subtitle Preview
  function syncSubtitleStageGeometry() {
    const video = el.videoPlayer;
    if (!video || !video.videoWidth || !video.videoHeight) return;

    const frameRect = el.playerFrame.getBoundingClientRect();
    const videoRatio = video.videoWidth / video.videoHeight;
    const frameRatio = frameRect.width / frameRect.height;

    let renderW, renderH, offsetX, offsetY;
    if (frameRatio > videoRatio) {
      renderH = frameRect.height;
      renderW = renderH * videoRatio;
      offsetX = (frameRect.width - renderW) / 2;
      offsetY = 0;
    } else {
      renderW = frameRect.width;
      renderH = renderW / videoRatio;
      offsetX = 0;
      offsetY = (frameRect.height - renderH) / 2;
    }

    el.subtitleStage.style.left = `${offsetX}px`;
    el.subtitleStage.style.top = `${offsetY}px`;
    el.subtitleStage.style.width = `${renderW}px`;
    el.subtitleStage.style.height = `${renderH}px`;

    applySubtitlePreviewStyle(renderW, renderH);
  }

  function applySubtitlePreviewStyle(renderW, renderH) {
    const stageRect = el.subtitleStage.getBoundingClientRect();
    const h = renderH || stageRect.height || 360;
    const w = renderW || stageRect.width || 640;
    const s = state.style;

    let scale = h / 1080;
    if (w < h) {
      scale = Math.min(scale, (w / 1080) * 1.15);
    }

    const fontSizePx = Math.max(12, s.font_size * scale);
    const marginVPx = Math.max(8, s.margin_v * (h / 1080));
    const outlinePx = Math.max(0, s.outline_width * scale);
    const shadowPx = Math.max(0, s.shadow_depth * scale);

    const ov = el.subtitleOverlay;
    ov.style.fontFamily = `"${s.font_name}", "IBM Plex Sans KR", "Noto Sans CJK KR", sans-serif`;
    ov.style.fontSize = `${fontSizePx.toFixed(1)}px`;
    ov.style.fontWeight = s.bold ? "700" : "400";
    ov.style.color = s.text_color;
    ov.style.marginBottom = `${marginVPx.toFixed(1)}px`;
    ov.style.transitionDuration = `${s.fade_ms}ms`;

    if (s.box_enabled) {
      ov.style.background = `rgba(0, 0, 0, ${s.box_opacity})`;
      ov.style.padding = `${(6 * scale).toFixed(1)}px ${(16 * scale).toFixed(1)}px`;
      ov.style.borderRadius = `${(6 * scale).toFixed(1)}px`;
      ov.style.textShadow = "none";
      ov.style.webkitTextStroke = "0px transparent";
    } else {
      ov.style.background = "transparent";
      ov.style.padding = "0";
      ov.style.borderRadius = "0";
      // Layered crisp outline + subtle drop shadow matching libass BorderStyle=1
      const c = s.outline_color;
      const o = outlinePx.toFixed(2);
      const shadows = [];
      if (outlinePx > 0.1) {
        const dirs = [
          [-1, -1], [0, -1], [1, -1],
          [-1, 0], [1, 0],
          [-1, 1], [0, 1], [1, 1],
        ];
        dirs.forEach(([dx, dy]) => {
          shadows.push(`${(dx * o).toFixed(2)}px ${(dy * o).toFixed(2)}px 0 ${c}`);
        });
      }
      if (shadowPx > 0.1) {
        shadows.push(`0 ${(shadowPx * 1.4).toFixed(2)}px ${(shadowPx * 3).toFixed(2)}px rgba(0,0,0,0.65)`);
      }
      ov.style.textShadow = shadows.join(", ");
    }
  }

  // Live Playback Subtitle Sync Loop
  function updateLiveSubtitle() {
    const t = el.videoPlayer.currentTime || 0;
    el.playheadTimecode.textContent = formatTime(t);

    if (state.viewingRendered) {
      el.subtitleOverlay.classList.remove("visible");
      return;
    }

    let foundIdx = -1;
    for (let i = 0; i < state.cues.length; i++) {
      const cue = state.cues[i];
      if (t >= cue.start && t <= cue.end) {
        foundIdx = i;
        break;
      }
    }

    if (foundIdx !== -1) {
      const text = state.cues[foundIdx].text;
      if (el.subtitleOverlay.textContent !== text) {
        el.subtitleOverlay.textContent = text;
      }
      el.subtitleOverlay.classList.add("visible");
    } else {
      el.subtitleOverlay.classList.remove("visible");
    }

    if (foundIdx !== state.activeCueIndex) {
      const prevRow = el.cueList.querySelector(".cue-row.active");
      if (prevRow) prevRow.classList.remove("active");
      state.activeCueIndex = foundIdx;
      if (foundIdx !== -1) {
        const curRow = el.cueList.querySelector(`.cue-row[data-idx="${foundIdx}"]`);
        if (curRow) {
          curRow.classList.add("active");
          if (el.chkAutoScroll.checked && !el.videoPlayer.paused) {
            curRow.scrollIntoView({ block: "nearest", behavior: "smooth" });
          }
        }
      }
    }
  }

  function startRafLoop() {
    function tick() {
      if (state.projectId) updateLiveSubtitle();
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  // Cue List Rendering & Editing
  function renderCueList() {
    el.cueCountBadge.textContent = `${state.cues.length}줄`;
    el.cueList.innerHTML = "";

    if (state.cues.length === 0) {
      el.cueList.appendChild(el.cueEmpty);
      el.cueEmpty.classList.remove("hidden");
      updateActionButtons();
      return;
    }

    const frag = document.createDocumentFragment();
    state.cues.forEach((cue, idx) => {
      const row = document.createElement("div");
      row.className = "cue-row";
      row.dataset.idx = String(idx);
      if (idx === state.selectedCueIndex) row.classList.add("selected");
      if (idx === state.activeCueIndex) row.classList.add("active");

      // # / Seek Button
      const idxBtn = document.createElement("button");
      idxBtn.type = "button";
      idxBtn.className = "cue-idx-btn";
      idxBtn.textContent = String(idx + 1);
      idxBtn.title = "이 위치부터 재생";
      idxBtn.addEventListener("click", () => {
        selectCue(idx);
        if (state.projectId) {
          el.videoPlayer.currentTime = cue.start;
          el.videoPlayer.play().catch(() => {});
        }
      });

      // Start time cell
      const startCell = document.createElement("div");
      startCell.className = "time-cell";
      const startInput = document.createElement("input");
      startInput.type = "text";
      startInput.className = "cue-time-input";
      startInput.value = formatTime(cue.start);
      startInput.ariaLabel = `${idx + 1}번 자막 시작 시간`;
      startInput.addEventListener("focus", () => selectCue(idx));
      startInput.addEventListener("change", () => {
        const val = parseTime(startInput.value);
        cue.start = Math.round(val * 1000) / 1000;
        if (cue.end <= cue.start + 0.1) cue.end = Math.round((cue.start + 0.5) * 1000) / 1000;
        renderCueList();
        persistCuesDebounced();
      });

      const snapStart = document.createElement("button");
      snapStart.type = "button";
      snapStart.className = "btn-snap";
      snapStart.textContent = "[";
      snapStart.title = "현재 재생 위치를 시작 시간으로 설정";
      snapStart.addEventListener("click", () => snapCueTime(idx, "start"));
      startCell.append(startInput, snapStart);

      // End time cell
      const endCell = document.createElement("div");
      endCell.className = "time-cell";
      const endInput = document.createElement("input");
      endInput.type = "text";
      endInput.className = "cue-time-input";
      endInput.value = formatTime(cue.end);
      endInput.ariaLabel = `${idx + 1}번 자막 종료 시간`;
      endInput.addEventListener("focus", () => selectCue(idx));
      endInput.addEventListener("change", () => {
        const val = parseTime(endInput.value);
        cue.end = Math.round(Math.max(cue.start + 0.15, val) * 1000) / 1000;
        renderCueList();
        persistCuesDebounced();
      });

      const snapEnd = document.createElement("button");
      snapEnd.type = "button";
      snapEnd.className = "btn-snap";
      snapEnd.textContent = "]";
      snapEnd.title = "현재 재생 위치를 종료 시간으로 설정";
      snapEnd.addEventListener("click", () => snapCueTime(idx, "end"));
      endCell.append(endInput, snapEnd);

      // Text input
      const textInput = document.createElement("textarea");
      textInput.className = "cue-text-input";
      textInput.rows = Math.max(1, cue.text.split("\n").length);
      textInput.value = cue.text;
      textInput.ariaLabel = `${idx + 1}번 자막 가사`;
      textInput.addEventListener("focus", () => selectCue(idx));
      textInput.addEventListener("input", () => {
        cue.text = textInput.value;
        textInput.rows = Math.max(1, cue.text.split("\n").length);
        updateLiveSubtitle();
        persistCuesDebounced();
      });

      // Row tools
      const tools = document.createElement("div");
      tools.className = "cue-row-tools";

      const mergeBtn = document.createElement("button");
      mergeBtn.type = "button";
      mergeBtn.className = "icon-btn";
      mergeBtn.textContent = "⤵";
      mergeBtn.title = "다음 줄과 합치기";
      mergeBtn.disabled = idx === state.cues.length - 1;
      mergeBtn.addEventListener("click", () => {
        if (idx + 1 >= state.cues.length) return;
        const next = state.cues[idx + 1];
        cue.end = Math.max(cue.end, next.end);
        cue.text = `${cue.text.trim()}\n${next.text.trim()}`;
        state.cues.splice(idx + 1, 1);
        reindexCues();
        renderCueList();
        persistCuesDebounced();
      });

      const addAfterBtn = document.createElement("button");
      addAfterBtn.type = "button";
      addAfterBtn.className = "icon-btn";
      addAfterBtn.textContent = "+";
      addAfterBtn.title = "아래에 새 자막 줄 삽입";
      addAfterBtn.addEventListener("click", () => {
        const start = cue.end + 0.05;
        const next = state.cues[idx + 1];
        const end = next ? Math.max(start + 0.4, Math.min(start + 3.0, next.start - 0.05)) : start + 3.0;
        state.cues.splice(idx + 1, 0, { id: 0, start, end, text: "새 가사 입력" });
        reindexCues();
        state.selectedCueIndex = idx + 1;
        renderCueList();
        persistCuesDebounced();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-btn danger";
      delBtn.textContent = "×";
      delBtn.title = "줄 삭제";
      delBtn.addEventListener("click", () => {
        state.cues.splice(idx, 1);
        reindexCues();
        renderCueList();
        persistCuesDebounced();
      });

      tools.append(mergeBtn, addAfterBtn, delBtn);
      row.append(idxBtn, startCell, endCell, textInput, tools);
      frag.appendChild(row);
    });

    el.cueList.appendChild(frag);
    updateActionButtons();
  }

  function selectCue(idx) {
    state.selectedCueIndex = idx;
    el.cueList.querySelectorAll(".cue-row.selected").forEach((r) => r.classList.remove("selected"));
    const row = el.cueList.querySelector(`.cue-row[data-idx="${idx}"]`);
    if (row) row.classList.add("selected");
  }

  function snapCueTime(idx, bound) {
    if (idx < 0 || idx >= state.cues.length || !state.projectId) return;
    const now = Math.round((el.videoPlayer.currentTime || 0) * 1000) / 1000;
    const cue = state.cues[idx];
    if (bound === "start") {
      cue.start = now;
      if (cue.end <= cue.start + 0.15) cue.end = Math.round((cue.start + 1.5) * 1000) / 1000;
    } else {
      cue.end = Math.max(cue.start + 0.15, now);
    }
    renderCueList();
    persistCuesDebounced();
  }

  function reindexCues() {
    state.cues.forEach((c, i) => {
      c.id = i + 1;
      c.start = Math.round(Math.max(0, c.start) * 1000) / 1000;
      c.end = Math.round(Math.max(c.start + 0.15, c.end) * 1000) / 1000;
    });
  }

  function nudgeAllCues(deltaSec) {
    if (state.cues.length === 0) return;
    state.cues.forEach((c) => {
      const dur = Math.max(0.2, c.end - c.start);
      c.start = Math.max(0, Math.round((c.start + deltaSec) * 1000) / 1000);
      c.end = Math.round((c.start + dur) * 1000) / 1000;
    });
    renderCueList();
    updateLiveSubtitle();
    persistCuesDebounced();
  }

  let persistTimer = null;
  function persistCuesDebounced() {
    if (!state.projectId) return;
    clearTimeout(persistTimer);
    persistTimer = setTimeout(async () => {
      try {
        await fetch(`/api/projects/${state.projectId}/cues`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cues: state.cues, style: state.style }),
        });
      } catch (_) {}
    }, 350);
  }

  // Run Sync Pipeline with SSE streaming
  async function startSyncJob() {
    if (!state.projectId || state.busy) return;

    state.busy = true;
    updateActionButtons();
    showBanner(el.syncBanner, "", "info");
    el.syncProgressCard.classList.remove("hidden");
    el.syncProgressFill.style.width = "4%";
    el.syncProgressPct.textContent = "4%";
    el.syncProgressMsg.textContent = "분석 파이프라인 시작 중...";
    el.syncStageDetail.textContent = state.mode === "align" ? "강제 정렬 준비" : "자동 음성 인식 준비";

    const startedAt = performance.now();
    clearInterval(state.elapsedTimer);
    state.elapsedTimer = setInterval(() => {
      el.syncElapsed.textContent = `${((performance.now() - startedAt) / 1000).toFixed(1)}s`;
    }, 200);

    try {
      const payload = {
        mode: state.mode,
        lyrics_text: state.mode === "align" ? el.lyricsTextarea.value : "",
        strip_section_tags: el.chkStripTags.checked,
        language: el.selectLanguage.value,
        model_size: el.selectModel.value,
        vocal_separation: el.chkVocalSep.checked,
        refine_alignment: el.chkRefine.checked,
      };

      const res = await fetch(`/api/projects/${state.projectId}/sync`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "싱크 작업 시작 실패");

      listenJobEvents(data.job_id, {
        onProgress: (ev) => {
          const pct = Math.max(2, Math.min(100, Math.round((ev.progress || 0) * 100)));
          el.syncProgressFill.style.width = `${pct}%`;
          el.syncProgressPct.textContent = `${pct}%`;
          el.syncProgressMsg.textContent = ev.message || "처리 중...";
          el.syncStageDetail.textContent = ev.stage || "";
        },
        onDone: (ev) => {
          clearInterval(state.elapsedTimer);
          state.busy = false;
          el.syncProgressFill.style.width = "100%";
          el.syncProgressPct.textContent = "100%";
          el.syncProgressMsg.textContent = "가사 싱크 분석 완료";

          const result = ev.result || {};
          state.cues = result.cues || [];
          state.selectedCueIndex = state.cues.length > 0 ? 0 : -1;
          renderCueList();
          updateActionButtons();

          const langNote = result.detected_language ? ` · 언어: ${result.detected_language}` : "";
          const vocalNote = result.vocal_separated ? " · 보컬 분리 적용" : "";
          showBanner(
            el.syncBanner,
            `총 ${state.cues.length}줄 싱크 완료 (${result.elapsed_sec || 0}초${langNote}${vocalNote}). 타임라인에서 확인·수정 후 '2. 하단 자막 & 출력'에서 렌더링하세요.`,
            "success"
          );
          if (state.cues.length > 0) {
            el.videoPlayer.currentTime = Math.max(0, state.cues[0].start - 0.3);
          }
        },
        onError: (msg) => {
          clearInterval(state.elapsedTimer);
          state.busy = false;
          el.syncProgressCard.classList.add("hidden");
          showBanner(el.syncBanner, `분석 오류: ${msg}`, "error");
          updateActionButtons();
        },
      });
    } catch (err) {
      clearInterval(state.elapsedTimer);
      state.busy = false;
      el.syncProgressCard.classList.add("hidden");
      showBanner(el.syncBanner, `요청 오류: ${err.message}`, "error");
      updateActionButtons();
    }
  }

  // Run FFmpeg Render Job
  async function startRenderJob() {
    if (!state.projectId || state.cues.length === 0 || state.busy) return;

    state.busy = true;
    updateActionButtons();
    showBanner(el.renderBanner, "", "info");
    el.downloadBox.classList.add("hidden");
    el.renderProgressCard.classList.remove("hidden");
    el.renderProgressFill.style.width = "3%";
    el.renderProgressPct.textContent = "3%";
    el.renderProgressMsg.textContent = "자막 생성 및 인코딩 시작 중...";

    try {
      const payload = {
        cues: state.cues,
        style: state.style,
        use_hw_encoder: el.chkHwEncode.checked,
        quality: el.selectQuality.value,
      };
      const res = await fetch(`/api/projects/${state.projectId}/render`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "렌더링 요청 실패");

      listenJobEvents(data.job_id, {
        onProgress: (ev) => {
          const pct = Math.max(3, Math.min(100, Math.round((ev.progress || 0) * 100)));
          el.renderProgressFill.style.width = `${pct}%`;
          el.renderProgressPct.textContent = `${pct}%`;
          el.renderProgressMsg.textContent = ev.message || "영상 인코딩 중...";
        },
        onDone: (ev) => {
          state.busy = false;
          updateActionButtons();
          el.renderProgressFill.style.width = "100%";
          el.renderProgressPct.textContent = "100%";
          el.renderProgressMsg.textContent = "MP4 렌더링 완료";

          const result = ev.result || {};
          state.renderedVideoUrl = `${result.download_url}?t=${Date.now()}`;
          el.linkDownloadMp4.href = result.download_url;
          el.linkDownloadMp4.download = result.output_filename || "lyrics_output.mp4";
          el.downloadTitle.textContent = `${result.output_filename || "출력 완료"}`;
          el.downloadMeta.textContent = `인코더: ${result.encoder || "libx264"} · 크기: ${formatBytes(result.file_size)} · ${result.elapsed_sec || 0}초`;
          el.downloadBox.classList.remove("hidden");
        },
        onError: (msg) => {
          state.busy = false;
          updateActionButtons();
          el.renderProgressCard.classList.add("hidden");
          showBanner(el.renderBanner, `렌더링 오류: ${msg}`, "error");
        },
      });
    } catch (err) {
      state.busy = false;
      updateActionButtons();
      el.renderProgressCard.classList.add("hidden");
      showBanner(el.renderBanner, `요청 오류: ${err.message}`, "error");
    }
  }

  function listenJobEvents(jobId, handlers) {
    const es = new EventSource(`/api/jobs/${jobId}/events`);
    es.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.status === "completed") {
          es.close();
          handlers.onDone(data);
        } else if (data.status === "failed") {
          es.close();
          handlers.onError(data.error || "알 수 없는 오류");
        } else {
          handlers.onProgress(data);
        }
      } catch (_) {}
    };
    es.onerror = () => {
      es.close();
      // Fallback final status check
      fetch(`/api/jobs/${jobId}`)
        .then((r) => r.json())
        .then((data) => {
          if (data.status === "completed") handlers.onDone(data);
          else if (data.status === "failed") handlers.onError(data.error || "작업 실패");
          else handlers.onError("서버 연결이 끊겼습니다.");
        })
        .catch(() => handlers.onError("서버 연결이 끊겼습니다."));
    };
  }

  // Export subtitle formats
  async function exportSubtitle(fmt) {
    if (!state.projectId || state.cues.length === 0) return;
    await fetch(`/api/projects/${state.projectId}/cues`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cues: state.cues, style: state.style }),
    });
    window.location.href = `/api/projects/${state.projectId}/subtitles/${fmt}`;
  }

  // Style Binding
  function syncStyleInputsFromState() {
    const s = state.style;
    el.selectFont.value = s.font_name || el.selectFont.value;
    el.rangeFontSize.value = String(s.font_size);
    el.valFontSize.textContent = `${s.font_size}px`;
    el.rangeMarginV.value = String(s.margin_v);
    el.valMarginV.textContent = `${s.margin_v}px`;
    el.rangeOutline.value = String(s.outline_width);
    el.valOutline.textContent = `${Number(s.outline_width).toFixed(1)}px`;
    el.colorText.value = s.text_color;
    el.colorOutline.value = s.outline_color;
    el.chkBold.checked = Boolean(s.bold);
    el.chkBoxBg.checked = Boolean(s.box_enabled);
    el.boxOpacityRow.classList.toggle("hidden", !s.box_enabled);
    el.rangeBoxOpacity.value = String(s.box_opacity);
    el.valBoxOpacity.textContent = `${Math.round(s.box_opacity * 100)}%`;
    el.chkFade.checked = s.fade_ms > 0;
    applySubtitlePreviewStyle();
  }

  function bindStyleControls() {
    el.selectFont.addEventListener("change", () => {
      state.style.font_name = el.selectFont.value;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.rangeFontSize.addEventListener("input", () => {
      state.style.font_size = Number(el.rangeFontSize.value);
      el.valFontSize.textContent = `${state.style.font_size}px`;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.rangeMarginV.addEventListener("input", () => {
      state.style.margin_v = Number(el.rangeMarginV.value);
      el.valMarginV.textContent = `${state.style.margin_v}px`;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.rangeOutline.addEventListener("input", () => {
      state.style.outline_width = Number(el.rangeOutline.value);
      el.valOutline.textContent = `${state.style.outline_width.toFixed(1)}px`;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.colorText.addEventListener("input", () => {
      state.style.text_color = el.colorText.value;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.colorOutline.addEventListener("input", () => {
      state.style.outline_color = el.colorOutline.value;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.chkBold.addEventListener("change", () => {
      state.style.bold = el.chkBold.checked;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.chkBoxBg.addEventListener("change", () => {
      state.style.box_enabled = el.chkBoxBg.checked;
      el.boxOpacityRow.classList.toggle("hidden", !state.style.box_enabled);
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.rangeBoxOpacity.addEventListener("input", () => {
      state.style.box_opacity = Number(el.rangeBoxOpacity.value);
      el.valBoxOpacity.textContent = `${Math.round(state.style.box_opacity * 100)}%`;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });
    el.chkFade.addEventListener("change", () => {
      state.style.fade_ms = el.chkFade.checked ? 120 : 0;
      applySubtitlePreviewStyle();
      persistCuesDebounced();
    });

    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.preset;
        const preset = STYLE_PRESETS[key];
        if (!preset) return;
        document.querySelectorAll("[data-preset]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        Object.assign(state.style, preset);
        syncStyleInputsFromState();
        persistCuesDebounced();
      });
    });
  }

  // Event Wiring
  function initEvents() {
    el.tabBtnSync.addEventListener("click", () => switchTab("sync"));
    el.tabBtnStyle.addEventListener("click", () => switchTab("style"));

    el.btnModeAuto.addEventListener("click", () => setMode("auto"));
    el.btnModeAlign.addEventListener("click", () => setMode("align"));
    el.lyricsTextarea.addEventListener("input", updateLyricsCounter);

    el.btnLoadLyricsFile.addEventListener("click", () => el.lyricsFileInput.click());
    el.lyricsFileInput.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const text = await file.text();
      el.lyricsTextarea.value = text;
      updateLyricsCounter();
      e.target.value = "";
    });

    el.btnImportLrcDirect.addEventListener("click", async () => {
      if (!state.projectId) {
        showBanner(el.syncBanner, "먼저 MP4 영상을 업로드해주세요.", "error");
        return;
      }
      const res = await fetch(`/api/projects/${state.projectId}/import-lrc`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lrc_text: el.lyricsTextarea.value }),
      });
      const data = await res.json();
      if (!res.ok) {
        showBanner(el.syncBanner, data.detail || "LRC 파싱 실패", "error");
        return;
      }
      state.cues = data.cues || [];
      renderCueList();
      showBanner(el.syncBanner, `LRC 타임스탬프 ${state.cues.length}줄을 바로 불러왔습니다.`, "success");
    });

    // Drag & drop upload
    el.btnPickVideo.addEventListener("click", (e) => {
      e.stopPropagation();
      el.videoFileInput.click();
    });
    el.dropzone.addEventListener("click", () => el.videoFileInput.click());
    el.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        el.videoFileInput.click();
      }
    });
    ["dragenter", "dragover"].forEach((evName) => {
      el.dropzone.addEventListener(evName, (e) => {
        e.preventDefault();
        el.dropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evName) => {
      el.dropzone.addEventListener(evName, (e) => {
        e.preventDefault();
        el.dropzone.classList.remove("dragover");
      });
    });
    el.dropzone.addEventListener("drop", (e) => {
      const file = e.dataTransfer?.files?.[0];
      if (file) uploadVideoFile(file);
    });
    el.videoFileInput.addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (file) uploadVideoFile(file);
      e.target.value = "";
    });

    // Video geometry observers
    el.videoPlayer.addEventListener("loadedmetadata", syncSubtitleStageGeometry);
    const ro = new ResizeObserver(() => syncSubtitleStageGeometry());
    ro.observe(el.playerFrame);

    // Sync / Render buttons
    el.btnStartSync.addEventListener("click", startSyncJob);
    el.btnRenderVideo.addEventListener("click", startRenderJob);

    // Preview final burned-in MP4
    el.btnPreviewRendered.addEventListener("click", () => {
      if (!state.renderedVideoUrl) return;
      const curTime = el.videoPlayer.currentTime || 0;
      state.viewingRendered = true;
      el.renderedPreviewBadge.classList.remove("hidden");
      el.videoPlayer.src = state.renderedVideoUrl;
      el.videoPlayer.addEventListener(
        "loadedmetadata",
        () => {
          el.videoPlayer.currentTime = Math.min(curTime, el.videoPlayer.duration || 0);
          el.videoPlayer.play().catch(() => {});
        },
        { once: true }
      );
    });

    el.btnBackToEditPreview.addEventListener("click", () => {
      if (!state.originalVideoUrl) return;
      const curTime = el.videoPlayer.currentTime || 0;
      state.viewingRendered = false;
      el.renderedPreviewBadge.classList.add("hidden");
      el.videoPlayer.src = state.originalVideoUrl;
      el.videoPlayer.addEventListener(
        "loadedmetadata",
        () => {
          el.videoPlayer.currentTime = Math.min(curTime, el.videoPlayer.duration || 0);
        },
        { once: true }
      );
    });

    // Nudge buttons
    document.querySelectorAll("[data-nudge]").forEach((btn) => {
      btn.addEventListener("click", () => nudgeAllCues(Number(btn.dataset.nudge)));
    });

    // Add manual cue
    el.btnAddCue.addEventListener("click", () => {
      const now = el.videoPlayer.currentTime || 0;
      const lastEnd = state.cues.length > 0 ? state.cues[state.cues.length - 1].end : 0;
      const start = Math.round(Math.max(now, lastEnd + 0.1) * 1000) / 1000;
      state.cues.push({ id: state.cues.length + 1, start, end: start + 3.0, text: "새 가사 입력" });
      state.selectedCueIndex = state.cues.length - 1;
      renderCueList();
      persistCuesDebounced();
    });

    // Exports
    el.btnExportSrt.addEventListener("click", () => exportSubtitle("srt"));
    el.btnExportAss.addEventListener("click", () => exportSubtitle("ass"));
    el.btnExportLrc.addEventListener("click", () => exportSubtitle("lrc"));

    // Reset & Shortcuts dialog
    el.btnResetProject.addEventListener("click", () => {
      if (state.busy) return;
      state.projectId = null;
      state.videoInfo = null;
      state.cues = [];
      state.renderedVideoUrl = null;
      state.viewingRendered = false;
      el.videoPlayer.pause();
      el.videoPlayer.removeAttribute("src");
      el.videoPlayer.load();
      el.playerFrame.classList.add("hidden");
      el.dropzone.classList.remove("hidden");
      el.downloadBox.classList.add("hidden");
      el.syncProgressCard.classList.add("hidden");
      el.renderProgressCard.classList.add("hidden");
      el.metaFilename.textContent = "영상 미선택";
      el.metaSpecs.textContent = "—";
      showBanner(el.syncBanner, "");
      showBanner(el.renderBanner, "");
      renderCueList();
      updateActionButtons();
    });

    el.btnShortcuts.addEventListener("click", () => el.shortcutsDialog.showModal());
    el.btnCloseShortcuts.addEventListener("click", () => el.shortcutsDialog.close());

    // Global studio keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (!state.projectId) return;

      if (e.code === "Space") {
        e.preventDefault();
        if (el.videoPlayer.paused) el.videoPlayer.play().catch(() => {});
        else el.videoPlayer.pause();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        el.videoPlayer.currentTime = Math.max(0, el.videoPlayer.currentTime - 2);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        el.videoPlayer.currentTime = Math.min(el.videoPlayer.duration || 0, el.videoPlayer.currentTime + 2);
      } else if (e.key === "[" && state.selectedCueIndex >= 0) {
        e.preventDefault();
        snapCueTime(state.selectedCueIndex, "start");
      } else if (e.key === "]" && state.selectedCueIndex >= 0) {
        e.preventDefault();
        snapCueTime(state.selectedCueIndex, "end");
      }
    });
  }

  // Boot
  bindStyleControls();
  initEvents();
  loadSystemInfo();
  startRafLoop();
})();
