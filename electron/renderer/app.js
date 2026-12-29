"use strict";

(() => {
  const state = {
    regions: [],
    bands: [],
    worldPresets: [],
    ctcssTones: [],
    devices: [],
    snap: null,
    lastRetuneSeq: -1,
    lastAptLines: 0,
    hoverFreqHz: null,
    dialAngle: 0,
    draggingDial: false,
    lastDialAngle: 0,
    audioEngine: null,
    lastPresetHash: "",
    lastHistoryHash: "",
    lastDecodedHash: "",
    appMode: "radio",
    adsbViewMode: "ppi",
    adsbRangeNm: 100,
    selectedIcao: null,
    followIcao: false,
    adsbSortKey: "msgs",
    adsbSortDir: -1,
    adsbSearch: "",
    adsbEmergencyIcao: null,
    radarSweepAngle: 0,
    radarAircraftPts: [],
    lastAdsbHash: "",
    mapCenterLat: 37.35,
    mapCenterLon: -122.0,
    mapZoom: 8,
    mapInitialized: false,
    mapDragging: false,
    mapDragStartX: 0,
    mapDragStartY: 0,
    mapDragMoved: false,
    mapTiles: new Map(),
  };

  // --- 48 kHz Stereo Drift-Locked AudioWorklet Player (gapless Chromium real-time audio thread) ---
  class StereoPcmPlayer {
    constructor(onStats) {
      this.ctx = null;
      this.node = null;
      this.started = false;
      this.abortCtrl = null;
      this.onStats = onStats || null;
      this.lastStats = { bufMs: 0, underruns: 0, ratio: 1.0 };
    }

    async start() {
      if (this.started) {
        if (this.ctx && this.ctx.state === "suspended") {
          await this.ctx.resume().catch(() => {});
        }
        return;
      }
      this.started = true;
      const workletCode = `
        class SdradRingPlayer extends AudioWorkletProcessor {
          constructor() {
            super();
            this.cap = 65536; // 1.36s @ 48 kHz
            this.mask = this.cap - 1;
            this.lBuf = new Float32Array(this.cap);
            this.rBuf = new Float32Array(this.cap);
            this.rPos = 0.0;
            this.wPos = 0;
            this.avail = 0.0;
            this.targetFill = 7200.0; // 150 ms smooth radio cushion
            this.primed = false;
            this.fadeGain = 0.0;
            this.lastL = 0.0;
            this.lastR = 0.0;
            this.underruns = 0;
            this.blocksSinceReport = 0;
            this.port.onmessage = (ev) => {
              if (ev.data === "flush") {
                this.rPos = 0.0; this.wPos = 0; this.avail = 0.0;
                this.primed = false; this.fadeGain = 0.0;
                return;
              }
              const i16 = new Int16Array(ev.data);
              const frames = i16.length >> 1;
              const scale = 1.0 / 32768.0;
              for (let i = 0; i < frames; i++) {
                this.lBuf[this.wPos] = i16[i * 2] * scale;
                this.rBuf[this.wPos] = i16[i * 2 + 1] * scale;
                this.wPos = (this.wPos + 1) & this.mask;
              }
              this.avail += frames;
              // Soft cap only if latency grows extreme (>550 ms)
              if (this.avail > 26400) {
                const drop = this.avail - this.targetFill;
                this.rPos = (this.rPos + drop) % this.cap;
                this.avail = this.targetFill;
              }
              if (!this.primed && this.avail >= 5760) { // 120 ms prefill
                this.primed = true;
              }
            };
          }
          process(_inputs, outputs) {
            const out = outputs[0];
            const outL = out[0];
            const outR = out[1] || out[0];
            const n = outL.length;

            // Adaptive proportional rate servo (+/-0.45%) tracks RTL-SDR vs soundcard clock drift seamlessly
            const err = this.avail - this.targetFill;
            const ratio = Math.max(0.9955, Math.min(1.0045, 1.0 + err * 0.0000018));

            if (!this.primed || this.avail < (n * ratio + 2.0)) {
              if (this.primed) this.underruns += 1;
              this.primed = false;
              // Exponentially decay last sample to zero so underruns never click/pop
              for (let i = 0; i < n; i++) {
                this.lastL *= 0.90;
                this.lastR *= 0.90;
                outL[i] = this.lastL;
                if (out[1]) outR[i] = this.lastR;
              }
              this.fadeGain = 0.0;
            } else {
              for (let i = 0; i < n; i++) {
                const i0 = Math.floor(this.rPos) & this.mask;
                const i1 = (i0 + 1) & this.mask;
                const frac = this.rPos - Math.floor(this.rPos);
                let sL = this.lBuf[i0] + (this.lBuf[i1] - this.lBuf[i0]) * frac;
                let sR = this.rBuf[i0] + (this.rBuf[i1] - this.rBuf[i0]) * frac;
                if (this.fadeGain < 1.0) {
                  this.fadeGain = Math.min(1.0, this.fadeGain + 0.015);
                  sL *= this.fadeGain;
                  sR *= this.fadeGain;
                }
                outL[i] = sL;
                if (out[1]) outR[i] = sR;
                this.lastL = sL;
                this.lastR = sR;
                this.rPos += ratio;
                if (this.rPos >= this.cap) this.rPos -= this.cap;
              }
              this.avail = Math.max(0.0, this.avail - n * ratio);
            }

            this.blocksSinceReport += 1;
            if (this.blocksSinceReport >= 375) { // ~1 second @ 48 kHz / 128
              this.blocksSinceReport = 0;
              this.port.postMessage({
                bufMs: Math.round((this.avail / 48.0)),
                underruns: this.underruns,
                ratio: Number(ratio.toFixed(5)),
              });
            }
            return true;
          }
        }
        registerProcessor("sdrad-ring-player", SdradRingPlayer);
      `;

      try {
        this.ctx = new AudioContext({ sampleRate: 48000, latencyHint: "playback" });
        const blobUrl = URL.createObjectURL(new Blob([workletCode], { type: "application/javascript" }));
        await this.ctx.audioWorklet.addModule(blobUrl);
        URL.revokeObjectURL(blobUrl);
        this.node = new AudioWorkletNode(this.ctx, "sdrad-ring-player", {
          numberOfInputs: 0,
          numberOfOutputs: 1,
          outputChannelCount: [2],
        });
        this.node.port.onmessage = (ev) => {
          if (ev.data && typeof ev.data.bufMs === "number") {
            const prevUr = this.lastStats.underruns;
            this.lastStats = ev.data;
            if (this.onStats) this.onStats(ev.data, ev.data.underruns > prevUr);
          }
        };
        this.node.connect(this.ctx.destination);
        if (this.ctx.state === "suspended") {
          await this.ctx.resume().catch(() => {});
        }
        this._pump();
      } catch (err) {
        reportFrontendLog("ERROR", "webaudio", `AudioWorklet init error: ${err.message}`);
      }
    }

    flush() {
      if (this.node) this.node.port.postMessage("flush");
    }

    async _pump() {
      let leftover = new Uint8Array(0);
      while (this.started) {
        try {
          this.abortCtrl = new AbortController();
          const resp = await fetch("/api/audio.pcm", { signal: this.abortCtrl.signal });
          if (!resp.ok || !resp.body) {
            await new Promise((r) => setTimeout(r, 500));
            continue;
          }
          const reader = resp.body.getReader();
          while (this.started) {
            const { value, done } = await reader.read();
            if (done) break;
            if (!value || value.length === 0) continue;
            let buf;
            if (leftover.length > 0) {
              buf = new Uint8Array(leftover.length + value.length);
              buf.set(leftover, 0);
              buf.set(value, leftover.length);
            } else {
              buf = value;
            }
            const aligned = buf.length & ~3; // 4 bytes per stereo int16 frame
            if (aligned > 0 && this.node) {
              const copy = buf.slice(0, aligned);
              this.node.port.postMessage(copy.buffer, [copy.buffer]);
            }
            leftover = aligned < buf.length ? buf.slice(aligned) : new Uint8Array(0);
          }
        } catch (_) {
          await new Promise((r) => setTimeout(r, 400));
        }
      }
    }
  }

  // --- API & Diagnostic Logging Helpers ---
  function reportFrontendLog(level, source, message) {
    fetch("/api/log", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ level, source, message }),
    }).catch(() => {});
  }

  window.addEventListener("error", (ev) => {
    reportFrontendLog("ERROR", "renderer", `${ev.message} (${ev.filename}:${ev.lineno})`);
  });
  window.addEventListener("unhandledrejection", (ev) => {
    reportFrontendLog("ERROR", "renderer", `Unhandled rejection: ${ev.reason}`);
  });

  async function refreshLogs() {
    try {
      const res = await fetch("/api/logs");
      const data = await res.json();
      document.getElementById("logFilePath").textContent = `Log: ${data.log_file || ""}`;
      const tb = document.getElementById("logsTableBody");
      tb.innerHTML = "";
      const entries = (data.entries || []).slice().reverse();
      for (const e of entries) {
        const tr = document.createElement("tr");
        const cls = e.level === "ERROR" ? "lvl-error" : e.level === "WARNING" ? "lvl-warning" : "lvl-info";
        tr.innerHTML = `
          <td class="mono">${e.ts}</td>
          <td class="mono ${cls}">${e.level}</td>
          <td class="mono subtle">${e.source}</td>
          <td>${e.message}</td>
        `;
        tb.appendChild(tr);
      }
      return data;
    } catch (_) {
      return null;
    }
  }

  async function apiCmd(cmd, args = {}) {
    const res = await fetch("/api/cmd", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cmd, ...args }),
    });
    return res.json();
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = document.getElementById("toastStatus");
    el.textContent = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.textContent = ""; }, 3500);
  }

  // --- Waterfall LUT & Buffer ---
  const WF_COLS = 512;
  const WF_ROWS = 110;
  const wfCanvas = document.createElement("canvas");
  wfCanvas.width = WF_COLS;
  wfCanvas.height = WF_ROWS;
  const wfCtx = wfCanvas.getContext("2d");
  const wfRowImg = wfCtx.createImageData(WF_COLS, 1);
  wfCtx.fillStyle = "#0d1118";
  wfCtx.fillRect(0, 0, WF_COLS, WF_ROWS);

  const WF_LUT = (() => {
    const stops = [
      [0, [13, 17, 24]],
      [60, [16, 32, 56]],
      [125, [14, 92, 145]],
      [180, [56, 189, 248]],
      [225, [245, 158, 11]],
      [255, [254, 242, 215]],
    ];
    const lut = new Uint8ClampedArray(256 * 3);
    for (let s = 0; s < stops.length - 1; s++) {
      const [i0, c0] = stops[s];
      const [i1, c1] = stops[s + 1];
      const span = Math.max(1, i1 - i0);
      for (let v = i0; v <= i1; v++) {
        const t = (v - i0) / span;
        lut[v * 3] = Math.round(c0[0] + t * (c1[0] - c0[0]));
        lut[v * 3 + 1] = Math.round(c0[1] + t * (c1[1] - c0[1]));
        lut[v * 3 + 2] = Math.round(c0[2] + t * (c1[2] - c0[2]));
      }
    }
    return lut;
  })();

  // --- Rendering: S-Meter, Rotary Dial, Spectrum + Waterfall ---
  function drawSMeter(sUnits, squelchOpen) {
    const c = document.getElementById("smeterCanvas");
    const ctx = c.getContext("2d");
    const w = c.width;
    const h = c.height;
    ctx.clearRect(0, 0, w, h);

    const segs = 24;
    const pad = 4;
    const gap = 2;
    const segW = (w - pad * 2 - gap * (segs - 1)) / segs;
    const active = Math.round(Math.max(0, Math.min(1, sUnits / 13.0)) * segs);

    for (let i = 0; i < segs; i++) {
      const x = pad + i * (segW + gap);
      let color = "#1f2b3c";
      if (i < active) {
        if (i < 12) color = squelchOpen ? "#22c55e" : "#38bdf8";
        else if (i < 18) color = "#f59e0b";
        else color = "#ef4444";
      }
      ctx.fillStyle = color;
      ctx.fillRect(x, 12, segW, 34);
    }

    ctx.fillStyle = "#98abc2";
    ctx.font = "10px monospace";
    const labels = [
      [0, "S1"], [0.23, "S3"], [0.46, "S6"], [0.69, "S9"], [0.88, "+20"],
    ];
    for (const [frac, txt] of labels) {
      ctx.fillText(txt, pad + frac * (w - pad * 2 - 18), 64);
    }
  }

  function drawDial() {
    const c = document.getElementById("dialCanvas");
    const ctx = c.getContext("2d");
    const w = c.width;
    const h = c.height;
    const cx = w / 2;
    const cy = h / 2;
    const r = 44;
    ctx.clearRect(0, 0, w, h);

    // Outer ring
    ctx.beginPath();
    ctx.arc(cx, cy, r + 5, 0, Math.PI * 2);
    ctx.strokeStyle = "#2a394e";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Knurled metallic body
    const grad = ctx.createRadialGradient(cx - 12, cy - 12, 4, cx, cy, r);
    grad.addColorStop(0, "#2c3d55");
    grad.addColorStop(1, "#131c28");
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Indicator dimple
    const dx = cx + Math.cos(state.dialAngle) * (r - 13);
    const dy = cy + Math.sin(state.dialAngle) * (r - 13);
    ctx.beginPath();
    ctx.arc(dx, dy, 5, 0, Math.PI * 2);
    ctx.fillStyle = "#38bdf8";
    ctx.fill();
  }

  function drawSpectrum(snap) {
    if (!snap || !snap.telemetry || !snap.telemetry.psd_db || snap.telemetry.psd_db.length < 8) return;
    const c = document.getElementById("spectrumCanvas");
    const rect = c.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const targetW = Math.round(rect.width * dpr);
    const targetH = Math.round(rect.height * dpr);
    if (c.width !== targetW || c.height !== targetH) {
      c.width = targetW;
      c.height = targetH;
    }

    const ctx = c.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    const w = rect.width;
    const h = rect.height;
    const scaleH = 26;
    const specH = Math.max(70, (h - scaleH) * 0.52);
    const wfY = scaleH + specH;
    const wfH = Math.max(30, h - wfY);

    const psd = snap.telemetry.psd_db;
    const nf = snap.telemetry.noise_floor_db;
    const dbMin = Math.max(-105, Math.min(-55, nf - 12));
    const dbMax = dbMin + 72;
    const spanDb = Math.max(1, dbMax - dbMin);

    // Advance waterfall by 1 row
    wfCtx.drawImage(wfCanvas, 0, 0, WF_COLS, WF_ROWS - 1, 0, 1, WF_COLS, WF_ROWS - 1);
    const data = wfRowImg.data;
    for (let x = 0; x < WF_COLS; x++) {
      const idx = Math.min(psd.length - 1, Math.floor((x / WF_COLS) * psd.length));
      const norm = Math.max(0, Math.min(1, (psd[idx] - dbMin) / spanDb));
      const ci = Math.round(norm * 255) * 3;
      const p = x * 4;
      data[p] = WF_LUT[ci];
      data[p + 1] = WF_LUT[ci + 1];
      data[p + 2] = WF_LUT[ci + 2];
      data[p + 3] = 255;
    }
    wfCtx.putImageData(wfRowImg, 0, 0);

    // Background & band scale header
    ctx.fillStyle = "#0d1219";
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = "#131b26";
    ctx.fillRect(0, 0, w, scaleH);
    ctx.strokeStyle = "#2a394e";
    ctx.beginPath();
    ctx.moveTo(0, scaleH);
    ctx.lineTo(w, scaleH);
    ctx.stroke();

    const fs = Math.max(256000, snap.sample_rate_hz || 1920000);
    const fStart = snap.hw_center_hz - fs * 0.5;
    const fEnd = snap.hw_center_hz + fs * 0.5;
    const freqToX = (f) => ((f - fStart) / fs) * w;

    // Frequency ticks
    const tickStep = fs >= 1500000 ? 250000 : 100000;
    const firstTick = Math.ceil(fStart / tickStep) * tickStep;
    ctx.font = "10.5px monospace";
    ctx.textAlign = "center";
    for (let tf = firstTick; tf <= fEnd; tf += tickStep) {
      const tx = freqToX(tf);
      ctx.strokeStyle = "#182230";
      ctx.beginPath();
      ctx.moveTo(tx, scaleH);
      ctx.lineTo(tx, wfY);
      ctx.stroke();
      ctx.fillStyle = "#98abc2";
      ctx.fillText((tf / 1e6).toFixed(2), tx, 16);
    }

    // Waterfall
    ctx.drawImage(wfCanvas, 0, wfY, w, wfH);

    // Squelch threshold line (Auto or Manual)
    const sqDb = nf + (snap.effective_squelch_db || 0);
    if ((snap.effective_squelch_db || 0) > 0.1) {
      const sqNorm = Math.max(0, Math.min(1, (sqDb - dbMin) / spanDb));
      const sqY = scaleH + specH * (1 - sqNorm);
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, sqY);
      ctx.lineTo(w, sqY);
      ctx.stroke();
      ctx.restore();
    }

    // Spectrum curve + translucent fill
    const nPts = psd.length;
    ctx.beginPath();
    for (let i = 0; i < nPts; i++) {
      const x = (i / (nPts - 1)) * w;
      const norm = Math.max(0, Math.min(1, (psd[i] - dbMin) / spanDb));
      const y = scaleH + specH * (1 - norm);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.lineTo(w, wfY);
    ctx.lineTo(0, wfY);
    ctx.closePath();
    const fillGrad = ctx.createLinearGradient(0, scaleH, 0, wfY);
    fillGrad.addColorStop(0, "rgba(56, 189, 248, 0.34)");
    fillGrad.addColorStop(1, "rgba(56, 189, 248, 0.04)");
    ctx.fillStyle = fillGrad;
    ctx.fill();

    // Tuned passband & needle
    const tuneX = freqToX(snap.freq_hz);
    const bwPx = Math.max(6, (snap.bandwidth_hz / fs) * w);
    ctx.fillStyle = "rgba(56, 189, 248, 0.16)";
    ctx.fillRect(tuneX - bwPx / 2, scaleH, bwPx, h - scaleH);
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(tuneX, 0);
    ctx.lineTo(tuneX, h);
    ctx.stroke();

    // Hover cursor
    if (state.hoverFreqHz !== null) {
      const hx = freqToX(state.hoverFreqHz);
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = "rgba(230, 237, 245, 0.45)";
      ctx.beginPath();
      ctx.moveTo(hx, scaleH);
      ctx.lineTo(hx, h);
      ctx.stroke();
      ctx.restore();
      const tag = `${(state.hoverFreqHz / 1e6).toFixed(4)} MHz`;
      const tx = Math.min(w - 108, Math.max(6, hx + 8));
      ctx.fillStyle = "rgba(16, 23, 33, 0.9)";
      ctx.fillRect(tx, scaleH + 6, 102, 19);
      ctx.fillStyle = "#e6edf5";
      ctx.textAlign = "center";
      ctx.fillText(tag, tx + 51, scaleH + 19);
    }

    ctx.restore();
  }

  // --- ADS-B 1090 MHz PPI Radar & Interactive Dark Aviation Map ---
  function altColor(altFt) {
    if (altFt == null) return "#98abc2";
    if (altFt < 10000) return "#38bdf8";   // Low / Approach
    if (altFt < 25000) return "#22c55e";   // Mid climb/descent
    return "#f59e0b";                       // High cruise FL250+
  }

  function altTrailColor(altFt, alpha) {
    if (altFt == null) return `rgba(152, 171, 194, ${alpha})`;
    if (altFt < 10000) return `rgba(56, 189, 248, ${alpha})`;
    if (altFt < 25000) return `rgba(34, 197, 94, ${alpha})`;
    return `rgba(245, 158, 11, ${alpha})`;
  }

  function isEmergencyAircraft(a) {
    if (!a) return false;
    return !!(a.emergency || a.squawk === "7700" || a.squawk === "7600" || a.squawk === "7500");
  }

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function drawAircraftIcon(ctx, x, y, headingDeg, category, color, isSel, isEmg) {
    const hdgRad = ((headingDeg || 0) * Math.PI) / 180;
    ctx.save();
    ctx.translate(x, y);

    if (isEmg) {
      ctx.beginPath();
      ctx.arc(0, 0, 13, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(239, 68, 68, 0.24)";
      ctx.fill();
      ctx.strokeStyle = "#ef4444";
      ctx.lineWidth = 1.6;
      ctx.stroke();
    } else if (isSel) {
      ctx.beginPath();
      ctx.arc(0, 0, 12, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.85)";
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }

    ctx.rotate(hdgRad);
    ctx.fillStyle = isEmg ? "#ef4444" : isSel ? "#f0f6fc" : color;
    ctx.strokeStyle = isEmg ? "#fecaca" : isSel ? "#38bdf8" : "#0a1017";
    ctx.lineWidth = 1;

    ctx.beginPath();
    if (category === "heavy" || category === "large") {
      // Swept-wing jet airliner silhouette
      ctx.moveTo(0, -10);
      ctx.lineTo(1.8, -4);
      ctx.lineTo(9.5, 1.5);
      ctx.lineTo(9.5, 3.6);
      ctx.lineTo(1.8, 0.8);
      ctx.lineTo(1.5, 6.2);
      ctx.lineTo(4.6, 8.6);
      ctx.lineTo(4.6, 9.8);
      ctx.lineTo(0, 8.3);
      ctx.lineTo(-4.6, 9.8);
      ctx.lineTo(-4.6, 8.6);
      ctx.lineTo(-1.5, 6.2);
      ctx.lineTo(-1.8, 0.8);
      ctx.lineTo(-9.5, 3.6);
      ctx.lineTo(-9.5, 1.5);
      ctx.lineTo(-1.8, -4);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    } else if (category === "light") {
      // Straight-wing prop plane
      ctx.moveTo(0, -8.5);
      ctx.lineTo(1.4, -2.5);
      ctx.lineTo(8, -1.5);
      ctx.lineTo(8, 0.6);
      ctx.lineTo(1.3, 0.6);
      ctx.lineTo(1.1, 5.5);
      ctx.lineTo(3.6, 7.2);
      ctx.lineTo(3.6, 8.4);
      ctx.lineTo(0, 7.2);
      ctx.lineTo(-3.6, 8.4);
      ctx.lineTo(-3.6, 7.2);
      ctx.lineTo(-1.1, 5.5);
      ctx.lineTo(-1.3, 0.6);
      ctx.lineTo(-8, 0.6);
      ctx.lineTo(-8, -1.5);
      ctx.lineTo(-1.4, -2.5);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    } else if (category === "rotorcraft") {
      // Helicopter cabin + tail boom + crossed rotor
      ctx.ellipse(0, -1, 3.2, 4.8, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0, 3.5);
      ctx.lineTo(0, 9.5);
      ctx.moveTo(-2.5, 9.2);
      ctx.lineTo(2.5, 9.2);
      ctx.moveTo(-7.5, -5.5);
      ctx.lineTo(7.5, 3.5);
      ctx.moveTo(7.5, -5.5);
      ctx.lineTo(-7.5, 3.5);
      ctx.strokeStyle = isEmg ? "#ef4444" : isSel ? "#f0f6fc" : color;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    } else if (category === "military" || category === "uav") {
      // Delta-wing military / UAV silhouette
      ctx.moveTo(0, -9.5);
      ctx.lineTo(7.5, 5.5);
      ctx.lineTo(2.2, 4.2);
      ctx.lineTo(0, 7.5);
      ctx.lineTo(-2.2, 4.2);
      ctx.lineTo(-7.5, 5.5);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    } else {
      // Standard directional chevron
      ctx.moveTo(0, -8.5);
      ctx.lineTo(6.2, 6);
      ctx.lineTo(0, 3);
      ctx.lineTo(-6.2, 6);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }

    ctx.restore();
  }

  function drawAircraftTag(ctx, a, x, y, col, isSel, isEmg) {
    const call = a.callsign || a.icao;
    const altTxt = a.altitude_ft != null
      ? (a.altitude_ft >= 18000 ? `FL${Math.round(a.altitude_ft / 100)}` : `${a.altitude_ft}ft`)
      : "—";
    const spdTxt = a.speed_kt != null ? `${Math.round(a.speed_kt)}kt` : "";
    const vrArrow = a.vrate_fpm > 250 ? "↑" : a.vrate_fpm < -250 ? "↓" : "";
    const sqTag = isEmg && a.squawk ? ` [${a.squawk}]` : "";
    ctx.font = "11px monospace";
    ctx.textAlign = "left";
    ctx.fillStyle = isEmg ? "#fecaca" : isSel ? "#f0f6fc" : col;
    ctx.fillText(`${call}${sqTag}`, x + 12, y - 2);
    ctx.fillStyle = "#98abc2";
    ctx.fillText(`${altTxt}${vrArrow} ${spdTxt}`.trim(), x + 12, y + 10);
  }

  function drawHomeMarker(ctx, x, y) {
    ctx.save();
    ctx.translate(x, y);
    ctx.strokeStyle = "#38bdf8";
    ctx.fillStyle = "rgba(56, 189, 248, 0.25)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(0, 0, 5.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(-9, 0);
    ctx.lineTo(9, 0);
    ctx.moveTo(0, -9);
    ctx.lineTo(0, 9);
    ctx.stroke();
    ctx.font = "10px monospace";
    ctx.fillStyle = "#38bdf8";
    ctx.textAlign = "left";
    ctx.fillText("QTH", 8, -6);
    ctx.restore();
  }

  // Web Mercator helpers for Dark Map mode
  function latLonToWorldPx(lat, lon, zoom) {
    const clampedLat = Math.max(-85.0511, Math.min(85.0511, lat));
    const scale = 256 * Math.pow(2, zoom);
    const x = ((lon + 180) / 360) * scale;
    const sinLat = Math.sin((clampedLat * Math.PI) / 180);
    const y = (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * scale;
    return { x, y };
  }

  function worldPxToLatLon(wx, wy, zoom) {
    const scale = 256 * Math.pow(2, zoom);
    const lon = (wx / scale) * 360 - 180;
    const n = Math.PI - (2 * Math.PI * wy) / scale;
    const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return { lat: Math.max(-85, Math.min(85, lat)), lon: ((lon + 540) % 360) - 180 };
  }

  function destLatLon(lat, lon, bearingDeg, distNm) {
    const R = 3440.065; // Earth radius in NM
    const d = distNm / R;
    const brg = (bearingDeg * Math.PI) / 180;
    const lat1 = (lat * Math.PI) / 180;
    const lon1 = (lon * Math.PI) / 180;
    const lat2 = Math.asin(
      Math.sin(lat1) * Math.cos(d) + Math.cos(lat1) * Math.sin(d) * Math.cos(brg)
    );
    const lon2 = lon1 + Math.atan2(
      Math.sin(brg) * Math.sin(d) * Math.cos(lat1),
      Math.cos(d) - Math.sin(lat1) * Math.sin(lat2)
    );
    return { lat: (lat2 * 180) / Math.PI, lon: (lon2 * 180) / Math.PI };
  }

  function getMapTile(z, tx, ty) {
    const n = 1 << z;
    if (ty < 0 || ty >= n) return null;
    const wx = ((tx % n) + n) % n;
    const key = `${z}/${wx}/${ty}`;
    let entry = state.mapTiles.get(key);
    if (entry) return entry;
    if (state.mapTiles.size > 140) {
      const oldest = state.mapTiles.keys().next().value;
      state.mapTiles.delete(oldest);
    }
    const img = new Image();
    img.crossOrigin = "anonymous";
    entry = { img, status: "loading" };
    state.mapTiles.set(key, entry);
    img.onload = () => {
      entry.status = "ok";
      if (state.appMode === "adsb" && state.adsbViewMode === "map" && state.snap) {
        drawAdsbCanvas(state.snap.adsb);
      }
    };
    img.onerror = () => {
      entry.status = "err";
    };
    img.src = `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/${z}/${ty}/${wx}`;
    return entry;
  }

  function drawPolarCoverage(ctx, polarMaxNm, homeLat, homeLon, toXY) {
    if (!Array.isArray(polarMaxNm) || polarMaxNm.length < 36) return;
    if (homeLat == null || homeLon == null) return;
    let maxVal = 0;
    for (let i = 0; i < 36; i++) {
      if (polarMaxNm[i] > maxVal) maxVal = polarMaxNm[i];
    }
    if (maxVal < 0.2) return;

    ctx.save();
    ctx.beginPath();
    for (let i = 0; i < 36; i++) {
      const brg = i * 10 + 5;
      const dist = Math.max(0, Number(polarMaxNm[i]) || 0);
      const pt = destLatLon(homeLat, homeLon, brg, dist);
      const xy = toXY(pt.lat, pt.lon);
      if (i === 0) ctx.moveTo(xy.x, xy.y);
      else ctx.lineTo(xy.x, xy.y);
    }
    ctx.closePath();
    ctx.fillStyle = "rgba(56, 189, 248, 0.11)";
    ctx.fill();
    ctx.strokeStyle = "rgba(56, 189, 248, 0.45)";
    ctx.lineWidth = 1.25;
    ctx.stroke();
    ctx.restore();
  }

  function drawDarkMap(ctx, w, h, adsb) {
    const list = (adsb && adsb.aircraft) || [];
    const positioned = list.filter((a) => a.lat != null && a.lon != null);
    const homeLat = adsb && adsb.home_lat != null ? adsb.home_lat : (state.snap ? state.snap.home_lat : null);
    const homeLon = adsb && adsb.home_lon != null ? adsb.home_lon : (state.snap ? state.snap.home_lon : null);

    // Initialize map center once from Home QTH or mean traffic
    if (!state.mapInitialized) {
      if (homeLat != null && homeLon != null) {
        state.mapCenterLat = homeLat;
        state.mapCenterLon = homeLon;
        state.mapInitialized = true;
      } else if (positioned.length > 0) {
        let sLat = 0;
        let sLon = 0;
        for (const a of positioned) {
          sLat += a.lat;
          sLon += a.lon;
        }
        state.mapCenterLat = sLat / positioned.length;
        state.mapCenterLon = sLon / positioned.length;
        state.mapInitialized = true;
      }
    }

    // Follow-lock selected aircraft
    if (state.followIcao && state.selectedIcao) {
      const target = positioned.find((a) => a.icao === state.selectedIcao);
      if (target) {
        state.mapCenterLat = target.lat;
        state.mapCenterLon = target.lon;
      }
    }

    const z = Math.max(4, Math.min(13, Math.round(state.mapZoom)));
    const centerWorld = latLonToWorldPx(state.mapCenterLat, state.mapCenterLon, z);
    const originX = centerWorld.x - w / 2;
    const originY = centerWorld.y - h / 2;

    const toXY = (lat, lon) => {
      const wp = latLonToWorldPx(lat, lon, z);
      return { x: wp.x - originX, y: wp.y - originY };
    };

    // Dark base fill
    ctx.fillStyle = "#0a1017";
    ctx.fillRect(0, 0, w, h);

    // Online dark map tiles (Esri World Dark Gray Base) with seamless offline graticule fallback
    const minTx = Math.floor(originX / 256);
    const maxTx = Math.floor((originX + w) / 256);
    const minTy = Math.floor(originY / 256);
    const maxTy = Math.floor((originY + h) / 256);
    let anyTileOk = false;
    for (let ty = minTy; ty <= maxTy; ty++) {
      for (let tx = minTx; tx <= maxTx; tx++) {
        const tile = getMapTile(z, tx, ty);
        if (tile && tile.status === "ok") {
          ctx.drawImage(tile.img, Math.round(tx * 256 - originX), Math.round(ty * 256 - originY), 256, 256);
          anyTileOk = true;
        }
      }
    }

    // Aviation lat/lon graticule (stronger when offline, subtle overlay when tiles loaded)
    const topLeft = worldPxToLatLon(originX, originY, z);
    const botRight = worldPxToLatLon(originX + w, originY + h, z);
    const degStep = z <= 5 ? 5 : z <= 7 ? 2 : z <= 9 ? 1 : z <= 11 ? 0.5 : 0.25;
    ctx.strokeStyle = anyTileOk ? "rgba(56, 189, 248, 0.08)" : "rgba(56, 189, 248, 0.16)";
    ctx.lineWidth = 1;
    ctx.font = "10px monospace";
    ctx.fillStyle = "#6c829d";

    const latStart = Math.floor(botRight.lat / degStep) * degStep;
    const latEnd = Math.ceil(topLeft.lat / degStep) * degStep;
    for (let lat = latStart; lat <= latEnd; lat += degStep) {
      const p = toXY(lat, state.mapCenterLon);
      if (p.y < 0 || p.y > h) continue;
      ctx.beginPath();
      ctx.moveTo(0, p.y);
      ctx.lineTo(w, p.y);
      ctx.stroke();
      ctx.textAlign = "left";
      ctx.fillText(`${lat.toFixed(degStep < 1 ? 2 : 0)}°`, 6, p.y - 3);
    }

    const lonStart = Math.floor(topLeft.lon / degStep) * degStep;
    const lonEnd = Math.ceil(botRight.lon / degStep) * degStep;
    for (let lon = lonStart; lon <= lonEnd; lon += degStep) {
      const p = toXY(state.mapCenterLat, lon);
      if (p.x < 0 || p.x > w) continue;
      ctx.beginPath();
      ctx.moveTo(p.x, 0);
      ctx.lineTo(p.x, h);
      ctx.stroke();
      ctx.textAlign = "center";
      ctx.fillText(`${lon.toFixed(degStep < 1 ? 2 : 0)}°`, p.x, h - 6);
    }

    // Home QTH range rings + Antenna Polar Coverage polygon
    const rangeNm = state.adsbRangeNm || 100;
    if (homeLat != null && homeLon != null) {
      drawPolarCoverage(ctx, adsb && adsb.polar_max_nm, homeLat, homeLon, toXY);
      const hp = toXY(homeLat, homeLon);
      const edgePt = destLatLon(homeLat, homeLon, 0, rangeNm);
      const edgePx = toXY(edgePt.lat, edgePt.lon);
      const maxR = Math.abs(hp.y - edgePx.y);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.25)";
      ctx.lineWidth = 1;
      ctx.font = "10px monospace";
      ctx.fillStyle = "#7c94b0";
      ctx.textAlign = "left";
      for (let ring = 1; ring <= 4; ring++) {
        const r = (maxR * ring) / 4;
        ctx.beginPath();
        ctx.arc(hp.x, hp.y, r, 0, Math.PI * 2);
        ctx.stroke();
        const nm = Math.round((rangeNm * ring) / 4);
        ctx.fillText(`${nm} NM`, hp.x + 4, hp.y - r + 11);
      }
      drawHomeMarker(ctx, hp.x, hp.y);
    }

    // Aircraft trails & category icons
    state.radarAircraftPts = [];
    for (const a of positioned) {
      const col = altColor(a.altitude_ft);
      const isSel = a.icao === state.selectedIcao;
      const isEmg = isEmergencyAircraft(a);

      if (a.trail && a.trail.length > 1) {
        ctx.strokeStyle = isEmg
          ? "rgba(239, 68, 68, 0.85)"
          : isSel
            ? col
            : altTrailColor(a.altitude_ft, 0.48);
        ctx.lineWidth = isSel || isEmg ? 2.1 : 1.3;
        ctx.beginPath();
        a.trail.forEach((pt, idx) => {
          const p = toXY(pt[0], pt[1]);
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.stroke();
      }

      const p = toXY(a.lat, a.lon);
      state.radarAircraftPts.push({ icao: a.icao, x: p.x, y: p.y });
      if (p.x < -30 || p.x > w + 30 || p.y < -30 || p.y > h + 30) continue;
      drawAircraftIcon(ctx, p.x, p.y, a.heading_deg, a.category, col, isSel, isEmg);
      drawAircraftTag(ctx, a, p.x, p.y, col, isSel, isEmg);
    }

    // Bottom-left map status badge
    ctx.fillStyle = "rgba(10, 16, 23, 0.82)";
    ctx.fillRect(8, h - 24, 212, 18);
    ctx.fillStyle = "#98abc2";
    ctx.font = "10.5px monospace";
    ctx.textAlign = "left";
    const modeTag = anyTileOk ? `Z${z} • Dark Tiles` : `Z${z} • Offline Graticule`;
    ctx.fillText(`${modeTag} • ${state.mapCenterLat.toFixed(2)}, ${state.mapCenterLon.toFixed(2)}`, 14, h - 11);

    if (positioned.length === 0) {
      ctx.fillStyle = "rgba(10, 16, 23, 0.78)";
      ctx.fillRect(w / 2 - 195, 14, 390, 26);
      ctx.fillStyle = "#98abc2";
      ctx.font = "12px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Listening on 1090.0 MHz (2.0 MSps) — set Home QTH for instant Local CPR", w / 2, 31);
    }
  }

  function drawPpiRadar(ctx, w, h, adsb) {
    const cx = w / 2;
    const cy = h / 2;
    const maxR = Math.min(w, h) * 0.44;
    const rangeNm = state.adsbRangeNm || 100;

    ctx.fillStyle = "#0a1017";
    ctx.fillRect(0, 0, w, h);

    // Concentric range rings (25%, 50%, 75%, 100%)
    ctx.strokeStyle = "#1b2a3c";
    ctx.lineWidth = 1;
    ctx.font = "10.5px monospace";
    ctx.fillStyle = "#6c829d";
    ctx.textAlign = "left";
    for (let ring = 1; ring <= 4; ring++) {
      const r = (maxR * ring) / 4;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();
      const nm = Math.round((rangeNm * ring) / 4);
      ctx.fillText(`${nm} NM`, cx + 4, cy - r + 12);
    }

    // Crosshairs & compass labels
    ctx.strokeStyle = "#162231";
    ctx.beginPath();
    ctx.moveTo(cx - maxR, cy);
    ctx.lineTo(cx + maxR, cy);
    ctx.moveTo(cx, cy - maxR);
    ctx.lineTo(cx, cy + maxR);
    ctx.stroke();
    ctx.fillStyle = "#98abc2";
    ctx.textAlign = "center";
    ctx.fillText("N", cx, cy - maxR - 6);
    ctx.fillText("S", cx, cy + maxR + 14);
    ctx.fillText("E", cx + maxR + 10, cy + 4);
    ctx.fillText("W", cx - maxR - 10, cy + 4);

    // Subtle rotating radar sweep (respects reduced motion)
    if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      state.radarSweepAngle = (state.radarSweepAngle + 0.045) % (Math.PI * 2);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.22)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(cx + Math.cos(state.radarSweepAngle) * maxR, cy + Math.sin(state.radarSweepAngle) * maxR);
      ctx.stroke();
    }

    const list = (adsb && adsb.aircraft) || [];
    const positioned = list.filter((a) => a.lat != null && a.lon != null);
    const homeLat = adsb && adsb.home_lat != null ? adsb.home_lat : (state.snap ? state.snap.home_lat : null);
    const homeLon = adsb && adsb.home_lon != null ? adsb.home_lon : (state.snap ? state.snap.home_lon : null);
    state.radarAircraftPts = [];

    let refLat = homeLat;
    let refLon = homeLon;
    if (refLat == null || refLon == null) {
      if (positioned.length === 0) {
        ctx.fillStyle = "#98abc2";
        ctx.font = "13px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(
          "Listening on 1090.0 MHz (2.0 MSps) for Mode-S ADS-B aircraft...",
          cx,
          cy + 28
        );
        return;
      }
      let sumLat = 0;
      let sumLon = 0;
      for (const a of positioned) {
        sumLat += a.lat;
        sumLon += a.lon;
      }
      refLat = sumLat / positioned.length;
      refLon = sumLon / positioned.length;
    }

    const cosLat = Math.max(0.2, Math.cos((refLat * Math.PI) / 180));
    const nmToPx = maxR / rangeNm;
    const toXY = (lat, lon) => ({
      x: cx + (lon - refLon) * 60.0 * cosLat * nmToPx,
      y: cy - (lat - refLat) * 60.0 * nmToPx,
    });

    // Antenna polar coverage & Home QTH marker when QTH is set
    if (homeLat != null && homeLon != null) {
      drawPolarCoverage(ctx, adsb && adsb.polar_max_nm, homeLat, homeLon, toXY);
      drawHomeMarker(ctx, cx, cy);
    }

    if (positioned.length === 0) {
      ctx.fillStyle = "#98abc2";
      ctx.font = "12.5px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Listening on 1090.0 MHz (2.0 MSps) — Home QTH Local CPR active", cx, cy + 32);
      return;
    }

    for (const a of positioned) {
      const col = altColor(a.altitude_ft);
      const isSel = a.icao === state.selectedIcao;
      const isEmg = isEmergencyAircraft(a);

      // Altitude-colored flight trail
      if (a.trail && a.trail.length > 1) {
        ctx.strokeStyle = isEmg
          ? "rgba(239, 68, 68, 0.85)"
          : isSel
            ? col
            : altTrailColor(a.altitude_ft, 0.42);
        ctx.lineWidth = isSel || isEmg ? 2.0 : 1.2;
        ctx.beginPath();
        a.trail.forEach((pt, idx) => {
          const p = toXY(pt[0], pt[1]);
          if (idx === 0) ctx.moveTo(p.x, p.y);
          else ctx.lineTo(p.x, p.y);
        });
        ctx.stroke();
      }

      const p = toXY(a.lat, a.lon);
      state.radarAircraftPts.push({ icao: a.icao, x: p.x, y: p.y });
      drawAircraftIcon(ctx, p.x, p.y, a.heading_deg, a.category, col, isSel, isEmg);
      drawAircraftTag(ctx, a, p.x, p.y, col, isSel, isEmg);
    }
  }

  function drawAdsbCanvas(adsb) {
    const c = document.getElementById("radarCanvas");
    if (!c) return;
    const rect = c.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 20) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const tw = Math.round(rect.width * dpr);
    const th = Math.round(rect.height * dpr);
    if (c.width !== tw || c.height !== th) {
      c.width = tw;
      c.height = th;
    }

    const ctx = c.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);
    if (state.adsbViewMode === "map") {
      drawDarkMap(ctx, rect.width, rect.height, adsb);
    } else {
      drawPpiRadar(ctx, rect.width, rect.height, adsb);
    }
    ctx.restore();
  }

  function sortAndFilterAircraft(list) {
    const q = state.adsbSearch.trim().toLowerCase();
    let arr = list.slice();
    if (q) {
      arr = arr.filter((a) =>
        (a.callsign && a.callsign.toLowerCase().includes(q)) ||
        (a.icao && a.icao.toLowerCase().includes(q)) ||
        (a.airline && a.airline.toLowerCase().includes(q)) ||
        (a.registration && a.registration.toLowerCase().includes(q)) ||
        (a.country && a.country.toLowerCase().includes(q)) ||
        (a.squawk && a.squawk.includes(q))
      );
    }

    const key = state.adsbSortKey;
    const dir = state.adsbSortDir;
    arr.sort((a, b) => {
      // Always bubble active emergencies to top
      const ea = isEmergencyAircraft(a) ? 1 : 0;
      const eb = isEmergencyAircraft(b) ? 1 : 0;
      if (ea !== eb) return eb - ea;

      if (key === "flight") {
        const sa = (a.callsign || a.icao || "").toUpperCase();
        const sb = (b.callsign || b.icao || "").toUpperCase();
        return sa.localeCompare(sb) * dir;
      }
      const fieldMap = {
        dist: "distance_nm",
        alt: "altitude_ft",
        spd: "speed_kt",
        hdg: "heading_deg",
        vr: "vrate_fpm",
        msgs: "msg_count",
        age: "age_sec",
      };
      const f = fieldMap[key] || "msg_count";
      const va = a[f];
      const vb = b[f];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va - vb) * dir;
    });
    return arr;
  }

  function updateAdsbView(snap) {
    const adsb = snap.adsb || { aircraft: [], tracked_count: 0, with_position: 0, frames_per_sec: 0 };
    document.getElementById("adsbStatsSummary").textContent =
      `${adsb.tracked_count} tracked • ${adsb.with_position} pos • ${(adsb.frames_per_sec || 0).toFixed(1)} msg/s`;

    // Sync persisted 1090 MHz gain slider from SSE
    const adsbGain = snap.adsb_gain_tenth_db != null ? snap.adsb_gain_tenth_db : snap.gain_tenth_db;
    const gSlider = document.getElementById("adsbGainSlider");
    if (document.activeElement !== gSlider && adsbGain != null) gSlider.value = adsbGain;
    document.getElementById("adsbGainVal").textContent = `${((adsbGain || 0) / 10).toFixed(1)} dB`;

    // Sync Home QTH badge
    const hLat = snap.home_lat != null ? snap.home_lat : adsb.home_lat;
    const hLon = snap.home_lon != null ? snap.home_lon : adsb.home_lon;
    const qthBadge = document.getElementById("adsbQthBadge");
    if (hLat != null && hLon != null) {
      qthBadge.textContent = `QTH: ${Number(hLat).toFixed(3)}, ${Number(hLon).toFixed(3)}`;
    } else {
      qthBadge.textContent = "QTH: Not set";
    }

    // Sync SBS-1 :30003 toggle button
    const sbsBtn = document.getElementById("adsbSbsBtn");
    const sbsOn = !!snap.adsb_sbs_enabled;
    sbsBtn.classList.toggle("active", sbsOn);
    sbsBtn.textContent = sbsOn ? "SBS-1 :30003 ON" : "SBS-1 :30003";

    // Sync Follow button state
    const followBtn = document.getElementById("mapFollowBtn");
    if (followBtn) followBtn.classList.toggle("active", !!state.followIcao);

    // Emergency Squawk Alert Banner (7700 / 7600 / 7500)
    const emgList = (adsb.aircraft || []).filter(isEmergencyAircraft);
    const emgBanner = document.getElementById("adsbEmergencyBanner");
    if (emgList.length > 0) {
      const e = emgList[0];
      state.adsbEmergencyIcao = e.icao;
      const reason = e.squawk === "7700" || e.emergency === "EMERGENCY"
        ? "GENERAL EMERGENCY"
        : e.squawk === "7600" || e.emergency === "RADIO_FAIL"
          ? "LOST COMMS"
          : "HIJACK";
      const altStr = e.altitude_ft != null ? ` • ${e.altitude_ft.toLocaleString()} ft` : "";
      const distStr = e.distance_nm != null ? ` • ${e.distance_nm.toFixed(1)} NM` : "";
      document.getElementById("adsbEmergencyText").textContent =
        `EMERGENCY SQUAWK ${e.squawk || ""} (${reason}) — ${e.callsign || e.icao} (${e.icao})${altStr}${distStr}`;
      emgBanner.classList.remove("hidden");
    } else {
      state.adsbEmergencyIcao = null;
      emgBanner.classList.add("hidden");
    }

    drawAdsbCanvas(adsb);

    const hash = [
      JSON.stringify(adsb.aircraft),
      state.selectedIcao,
      state.followIcao,
      state.adsbSortKey,
      state.adsbSortDir,
      state.adsbSearch,
    ].join("|");

    if (hash !== state.lastAdsbHash) {
      state.lastAdsbHash = hash;
      const sorted = sortAndFilterAircraft(adsb.aircraft || []);
      const tb = document.getElementById("adsbTableBody");
      tb.innerHTML = "";
      let selObj = (adsb.aircraft || []).find((a) => a.icao === state.selectedIcao) || null;

      for (const a of sorted) {
        const tr = document.createElement("tr");
        const isEmg = isEmergencyAircraft(a);
        if (a.icao === state.selectedIcao) tr.classList.add("row-selected");
        if (isEmg) tr.classList.add("row-emergency");
        const vr = a.vrate_fpm != null ? (a.vrate_fpm > 0 ? `+${a.vrate_fpm}` : `${a.vrate_fpm}`) : "—";
        const distTxt = a.distance_nm != null ? `${a.distance_nm.toFixed(1)}` : "—";
        const subMeta = [a.icao, a.registration].filter(Boolean).join(" • ");
        const sqHtml = isEmg && a.squawk ? ` <span class="adsb-squawk-emg mono">${escapeHtml(a.squawk)}</span>` : "";
        tr.innerHTML = `
          <td>
            <strong>${escapeHtml(a.flag ? `${a.flag} ` : "")}${escapeHtml(a.callsign || "—")}</strong>${sqHtml}
            <div class="mono subtle">${escapeHtml(subMeta)}</div>
          </td>
          <td class="mono">${distTxt}</td>
          <td class="mono">${a.altitude_ft != null ? a.altitude_ft.toLocaleString() : "—"}</td>
          <td class="mono">${a.speed_kt != null ? Math.round(a.speed_kt) : "—"}</td>
          <td class="mono">${a.heading_deg != null ? `${Math.round(a.heading_deg)}°` : "—"}</td>
          <td class="mono">${vr}</td>
          <td class="mono">${a.msg_count}</td>
          <td class="mono subtle">${(a.age_sec || 0).toFixed(0)}s</td>
        `;
        tr.addEventListener("click", () => {
          state.selectedIcao = a.icao;
          state.lastAdsbHash = "";
          updateAdsbView(state.snap);
        });
        tb.appendChild(tr);
      }

      const card = document.getElementById("adsbSelectedCard");
      if (selObj) {
        const isEmg = isEmergencyAircraft(selObj);
        const posStr = selObj.lat != null ? `${selObj.lat.toFixed(4)}, ${selObj.lon.toFixed(4)}` : "Waiting for CPR fix";
        const distBrg = selObj.distance_nm != null
          ? `${selObj.distance_nm.toFixed(1)} NM @ ${selObj.bearing_deg != null ? `${Math.round(selObj.bearing_deg)}°` : "—"}`
          : "Set Home QTH";
        const regCountry = [selObj.registration, selObj.airline, selObj.country].filter(Boolean).join(" • ");
        const catLabel = selObj.category && selObj.category !== "unknown" ? selObj.category.toUpperCase() : "AIRCRAFT";
        const sqBadge = selObj.squawk
          ? `<span class="mono ${isEmg ? "adsb-squawk-emg" : ""}">SQK ${escapeHtml(selObj.squawk)}</span>`
          : "";
        card.innerHTML = `
          <div class="adsb-sel-top">
            <span class="adsb-sel-title">${escapeHtml(selObj.flag ? `${selObj.flag} ` : "")}${escapeHtml(selObj.callsign || selObj.icao)} <span class="mono subtle">(${escapeHtml(selObj.icao)})</span></span>
            <span class="subtle">${escapeHtml(regCountry || catLabel)} ${sqBadge}</span>
            <button id="selFollowBtn" class="btn btn-xs ${state.followIcao ? "active" : ""}">${state.followIcao ? "Following" : "Follow"}</button>
          </div>
          <div class="adsb-sel-meta mono">
            <span>Alt: <strong>${selObj.altitude_ft != null ? `${selObj.altitude_ft.toLocaleString()} ft` : "—"}</strong></span>
            <span>Spd: <strong>${selObj.speed_kt != null ? `${Math.round(selObj.speed_kt)} kt` : "—"}</strong></span>
            <span>Hdg: <strong>${selObj.heading_deg != null ? `${Math.round(selObj.heading_deg)}°` : "—"}</strong></span>
            <span>Dist: <strong>${escapeHtml(distBrg)}</strong></span>
            <span>Pos: <strong>${escapeHtml(posStr)}</strong></span>
            <span>RSSI: <strong>${selObj.rssi_db != null ? `${selObj.rssi_db} dB` : "—"}</strong></span>
          </div>
        `;
        const selFollow = document.getElementById("selFollowBtn");
        if (selFollow) {
          selFollow.addEventListener("click", () => {
            state.followIcao = !state.followIcao;
            if (state.followIcao && state.adsbViewMode !== "map") {
              setAdsbViewMode("map");
            }
            state.lastAdsbHash = "";
            updateAdsbView(state.snap);
          });
        }
      } else {
        card.textContent =
          adsb.tracked_count > 0
            ? "Click any aircraft on the radar scope, dark map, or table to inspect flight telemetry."
            : "1090.0 MHz ADS-B active — connect a VHF/UHF or 1090 MHz antenna (or switch to Demo simulator to test live flights).";
      }
    }
  }

  function setAdsbViewMode(mode) {
    state.adsbViewMode = mode === "map" ? "map" : "ppi";
    document.getElementById("adsbModePpiBtn").classList.toggle("active", state.adsbViewMode === "ppi");
    document.getElementById("adsbModeMapBtn").classList.toggle("active", state.adsbViewMode === "map");
    document.getElementById("mapOverlayControls").classList.toggle("hidden", state.adsbViewMode !== "map");
    document.getElementById("adsbScopeTitle").textContent =
      state.adsbViewMode === "map" ? "1090 MHz ADS-B Dark Aviation Map" : "1090 MHz ADS-B Air Traffic Radar";
    const canvas = document.getElementById("radarCanvas");
    canvas.classList.toggle("map-grab", state.adsbViewMode === "map");
    canvas.classList.remove("map-grabbing");
    if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
  }

  function updateAdsbSortHeaders() {
    document.querySelectorAll(".adsb-data-table th.sortable").forEach((th) => {
      const k = th.dataset.sort;
      const base = th.dataset.label || th.textContent.replace(/\s*[▲▼]$/, "");
      th.dataset.label = base;
      const active = k === state.adsbSortKey;
      th.classList.toggle("sort-active", active);
      th.textContent = active ? `${base} ${state.adsbSortDir > 0 ? "▲" : "▼"}` : base;
    });
  }

  // --- UI Population Helpers ---
  function renderBands() {
    const bar = document.getElementById("bandBar");
    bar.innerHTML = "";
    for (const b of state.bands) {
      const btn = document.createElement("button");
      btn.className = "btn band-btn";
      btn.dataset.bandId = b.id;
      btn.textContent = b.short_label;
      btn.title = b.name;
      btn.addEventListener("click", () => apiCmd("select_band", { band_id: b.id }));
      bar.appendChild(btn);
    }
    renderBandChannels();
  }

  function renderBandChannels() {
    const ul = document.getElementById("channelsList");
    ul.innerHTML = "";
    const curId = state.snap ? state.snap.band_id : "fm";
    const band = state.bands.find((b) => b.id === curId) || state.bands[0];
    if (!band || !band.channels.length) {
      const li = document.createElement("li");
      li.innerHTML = `<span class="subtle">No fixed channels in this band — type any frequency above or scan.</span>`;
      ul.appendChild(li);
      return;
    }
    for (const ch of band.channels) {
      const li = document.createElement("li");
      li.innerHTML = `
        <div class="item-main">
          <span class="item-title">${ch.name}</span>
          <span class="item-sub mono">${(ch.freq_hz / 1e6).toFixed(4)} MHz • ${ch.mode}</span>
        </div>
        <span class="mono subtle">${ch.code}</span>
      `;
      li.addEventListener("click", () =>
        apiCmd("tune", { freq_hz: ch.freq_hz, mode: ch.mode, bandwidth_hz: ch.bandwidth_hz, band_id: ch.band_id })
      );
      ul.appendChild(li);
    }
  }

  function renderWorldPresets() {
    const q = document.getElementById("worldSearch").value.trim().toLowerCase();
    const cat = document.getElementById("worldCatFilter").value;
    const ul = document.getElementById("worldList");
    ul.innerHTML = "";
    const filtered = state.worldPresets.filter((wp) => {
      if (cat && wp.category !== cat) return false;
      if (!q) return true;
      return (
        wp.name.toLowerCase().includes(q) ||
        wp.notes.toLowerCase().includes(q) ||
        wp.freq_mhz.includes(q) ||
        wp.category.toLowerCase().includes(q)
      );
    });
    for (const wp of filtered.slice(0, 120)) {
      const li = document.createElement("li");
      li.innerHTML = `
        <div class="item-main">
          <span class="item-title">${wp.name}</span>
          <span class="item-sub">${wp.notes || wp.category}</span>
        </div>
        <span class="mono subtle">${wp.freq_mhz} MHz • ${wp.mode}</span>
      `;
      li.addEventListener("click", () =>
        apiCmd("tune", { freq_hz: wp.freq_hz, mode: wp.mode, bandwidth_hz: wp.bandwidth_hz, band_id: wp.band_id })
      );
      ul.appendChild(li);
    }
  }

  function renderDevices(devices, activeUri) {
    state.devices = devices;
    for (const selId of ["sdrSelect", "hwDeviceSelect"]) {
      const sel = document.getElementById(selId);
      if (!sel) continue;
      sel.innerHTML = "";
      for (const d of devices) {
        const opt = document.createElement("option");
        opt.value = d.uri;
        opt.textContent = d.display_label;
        if (d.uri === activeUri) opt.selected = true;
        sel.appendChild(opt);
      }
      if (selId === "sdrSelect") {
        const cSoapy = document.createElement("option");
        cSoapy.value = "__custom_soapy__";
        cSoapy.textContent = "Custom SoapySDR / Network...";
        sel.appendChild(cSoapy);
      }
    }
  }

  function applySnapshot(snap) {
    const prevBand = state.snap ? state.snap.band_id : null;
    state.snap = snap;

    // Sync Radio vs ADS-B 1090 mode layout
    const appMode = snap.app_mode === "adsb" ? "adsb" : "radio";
    state.appMode = appMode;
    document.getElementById("app").classList.toggle("adsb-mode", appMode === "adsb");
    document.getElementById("adsbSection").classList.toggle("hidden", appMode !== "adsb");
    document.getElementById("appModeRadioBtn").classList.toggle("active", appMode === "radio");
    document.getElementById("appModeAdsbBtn").classList.toggle("active", appMode === "adsb");
    if (appMode === "adsb") {
      document.getElementById("deviceStatus").textContent = `${snap.device_label} • 1090 MHz ADS-B`;
      updateAdsbView(snap);
      return;
    }

    if (snap.retune_seq !== state.lastRetuneSeq) {
      state.lastRetuneSeq = snap.retune_seq;
      if (state.audioEngine) state.audioEngine.flush();
    }

    document.getElementById("freqMhz").textContent = snap.freq_mhz;
    const modeLabel = snap.mode === "WFM" ? (snap.stereo_fm ? "FM Stereo" : "FM Mono") : snap.mode;
    document.getElementById("channelBanner").textContent = `${snap.channel_name}   •   ${modeLabel}`;
    document.getElementById("deviceStatus").textContent = snap.device_label;

    // Warn clearly if HF-only Direct Sampling or Upconverter is active on VHF/FM/UHF (>30 MHz)
    const hw = snap.hw_settings || {};
    const hfOverride = (hw.direct_sampling && hw.direct_sampling !== 0) || (hw.upconverter_offset_hz && hw.upconverter_offset_hz !== 0);
    const showHfWarn = hfOverride && snap.freq_hz >= 30_000_000;
    const warnEl = document.getElementById("hfWarnBanner");
    warnEl.classList.toggle("hidden", !showHfWarn);
    if (showHfWarn) {
      const reasons = [];
      if (hw.direct_sampling) reasons.push(`Direct Sampling (${hw.direct_sampling === 2 ? "Q-ADC" : "I-ADC"})`);
      if (hw.upconverter_offset_hz) reasons.push(`HF Upconverter (+${Math.round(hw.upconverter_offset_hz / 1e6)} MHz)`);
      document.getElementById("hfWarnText").textContent =
        `HF override active (${reasons.join(" + ")}) — normal FM / VHF / UHF reception is bypassed.`;
    }

    // Band highlight
    if (prevBand !== snap.band_id) {
      document.querySelectorAll(".band-btn").forEach((b) => b.classList.toggle("active", b.dataset.bandId === snap.band_id));
      renderBandChannels();
    }

    // Mode buttons (distinguish FM Stereo vs FM Mono)
    document.getElementById("autoModeBtn").classList.toggle("active", !!snap.auto_mode);
    document.querySelectorAll(".mode-btn").forEach((b) => {
      if (b.dataset.mode === "WFM") {
        const wantStereo = b.dataset.stereo === "true";
        b.classList.toggle("active", snap.mode === "WFM" && !!snap.stereo_fm === wantStereo);
      } else {
        b.classList.toggle("active", b.dataset.mode === snap.mode);
      }
    });

    // Rec / Replay / Stereo / NR
    const recBtn = document.getElementById("recBtn");
    recBtn.classList.toggle("recording", !!snap.is_recording);
    recBtn.textContent = snap.is_recording ? `■ ${snap.recording_sec.toFixed(1)}s` : "● Rec";

    const repBtn = document.getElementById("replayBtn");
    repBtn.textContent = snap.is_replaying ? `↺ ${snap.replay_remaining_sec.toFixed(1)}s` : "↺ Replay 10s";

    document.getElementById("stereoBtn").classList.toggle("active", !!snap.stereo_fm);
    document.getElementById("nrBtn").classList.toggle("active", !!snap.noise_reduction);

    // Volume / Mute / Auto-Squelch / RF Gain
    const volSlider = document.getElementById("volSlider");
    if (document.activeElement !== volSlider) volSlider.value = Math.round(snap.volume * 100);
    document.getElementById("volVal").textContent = snap.muted ? "Muted" : `${Math.round(snap.volume * 100)}%`;
    document.getElementById("muteBtn").classList.toggle("active", !!snap.muted);

    const sqAutoCb = document.getElementById("sqAutoCb");
    const sqSlider = document.getElementById("sqSlider");
    sqAutoCb.checked = !!snap.squelch_auto;
    sqSlider.disabled = !!snap.squelch_auto;
    if (document.activeElement !== sqSlider) sqSlider.value = Math.round(snap.squelch_snr_db);
    document.getElementById("sqVal").textContent = snap.squelch_auto
      ? `Auto (+${snap.effective_squelch_db.toFixed(1)} dB)`
      : snap.squelch_snr_db <= 0.1
        ? "Open"
        : `+${snap.squelch_snr_db.toFixed(0)} dB`;

    const rfAutoCb = document.getElementById("rfAutoCb");
    const rfSlider = document.getElementById("rfSlider");
    rfAutoCb.checked = !!snap.gain_auto;
    rfSlider.disabled = !!snap.gain_auto;
    if (document.activeElement !== rfSlider) rfSlider.value = snap.gain_tenth_db;
    document.getElementById("rfVal").textContent = snap.gain_auto ? "AGC" : `${(snap.gain_tenth_db / 10).toFixed(1)} dB`;

    // Scanner state
    const scanning = snap.scanner_state !== "IDLE";
    const scanBtn = document.getElementById("scanBtn");
    scanBtn.textContent = scanning ? "■ Stop Scan" : "▶ Scan for Chatter";
    document.getElementById("holdBtn").classList.toggle("active", snap.scanner_state === "HELD");
    document.getElementById("clearLockoutsBtn").textContent = `Lockouts (${snap.lockout_count})`;
    document.getElementById("scannerStatus").textContent = snap.scanner_status;

    // Telemetry, S-Meter, RDS, CTCSS, Spectrum
    const tel = snap.telemetry;
    if (tel) {
      document.getElementById("sLabel").textContent = tel.s_label;
      document.getElementById("snrReadout").textContent = `SNR +${tel.snr_db.toFixed(1)} dB`;
      const badge = document.getElementById("sqBadge");
      const open = tel.squelch_open && !snap.muted;
      badge.textContent = snap.muted ? "MUTED" : open ? "OPEN" : "SQUELCH";
      badge.className = `badge ${open ? "badge-open" : "badge-muted"}`;
      document.getElementById("afFill").style.width = `${Math.min(100, Math.round(tel.audio_rms * 240))}%`;
      drawSMeter(tel.s_units, open);

      // RDS / CTCSS marquee
      const parts = [];
      if (snap.mode === "WFM" && tel.rds) {
        const r = tel.rds;
        parts.push(r.pilot_locked && snap.stereo_fm ? "STEREO" : "MONO");
        const sid = r.station_name || r.callsign;
        if (sid) parts.push(`RDS: ${sid}`);
        if (r.pty_name) parts.push(r.pty_name);
        if (r.radio_text) parts.push(r.radio_text);
        document.getElementById("rdsDetailCard").textContent =
          parts.length > 1 ? parts.join("  •  ") : `${parts[0]}  •  Listening for 57 kHz RDS data...`;
      } else if (snap.mode === "NFM" && tel.ctcss_hz) {
        parts.push(`CTCSS: ${tel.ctcss_hz.toFixed(1)} Hz`);
        document.getElementById("ctcssReadout").textContent = `CTCSS: ${tel.ctcss_hz.toFixed(1)} Hz`;
      } else {
        document.getElementById("ctcssReadout").textContent = "CTCSS: —";
      }
      document.getElementById("rdsMarquee").textContent = parts.join("  •  ") || "Ready";

      if (tel.apt_lines > 0 && tel.apt_lines !== state.lastAptLines) {
        state.lastAptLines = tel.apt_lines;
        document.getElementById("aptBox").classList.remove("hidden");
        document.getElementById("aptImg").src = `/api/apt.png?t=${Date.now()}`;
      }

      if (!document.getElementById("app").classList.contains("simple-view")) {
        drawSpectrum(snap);
      }
    }

    // Presets list (update only on change)
    const pHash = JSON.stringify(snap.presets);
    if (pHash !== state.lastPresetHash) {
      state.lastPresetHash = pHash;
      const ul = document.getElementById("presetsList");
      ul.innerHTML = "";
      snap.presets.forEach((p, idx) => {
        const li = document.createElement("li");
        li.innerHTML = `
          <div class="item-main">
            <span class="item-title">${p.name}</span>
            <span class="item-sub mono">${(p.freq_hz / 1e6).toFixed(4)} MHz • ${p.mode}</span>
          </div>
          <button class="btn btn-xs del-preset-btn" title="Delete preset">&times;</button>
        `;
        li.addEventListener("click", (ev) => {
          if (ev.target.classList.contains("del-preset-btn")) {
            ev.stopPropagation();
            apiCmd("delete_preset", { index: idx });
          } else {
            apiCmd("tune_preset", { index: idx });
          }
        });
        ul.appendChild(li);
      });
    }

    // Chatter history table
    const hHash = JSON.stringify(snap.history);
    if (hHash !== state.lastHistoryHash) {
      state.lastHistoryHash = hHash;
      const tb = document.getElementById("chatterTableBody");
      tb.innerHTML = "";
      for (const ev of snap.history) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td class="mono">${ev.timestamp}</td>
          <td>${ev.label} <span class="mono subtle">(${ev.freq_mhz})</span></td>
          <td class="mono">${ev.mode}</td>
          <td class="mono">+${ev.peak_snr_db.toFixed(1)} dB</td>
        `;
        tr.addEventListener("click", () =>
          apiCmd("tune", { freq_hz: ev.freq_hz, mode: ev.mode, band_id: ev.band_id })
        );
        tb.appendChild(tr);
      }
    }

    // Decoded digital messages table
    const dHash = JSON.stringify(snap.decoded_messages);
    if (dHash !== state.lastDecodedHash) {
      state.lastDecodedHash = dHash;
      const tb = document.getElementById("decodedTableBody");
      tb.innerHTML = "";
      for (const m of snap.decoded_messages) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td class="mono">${m.timestamp}</td>
          <td class="mono">${m.kind}</td>
          <td>${m.summary}</td>
          <td>${m.detail}</td>
        `;
        tb.appendChild(tr);
      }
    }
  }

  // --- Wire Controls & Keyboard Shortcuts ---
  function wireUi() {
    const getCustomStep = () => {
      const v = Number(document.getElementById("stepSelect").value);
      return v > 0 ? v : null;
    };

    // App Mode Switcher: Radio vs ADS-B 1090 MHz Radar
    document.getElementById("appModeRadioBtn").addEventListener("click", async () => {
      await apiCmd("set_app_mode", { mode: "radio" });
      if (state.audioEngine) {
        state.audioEngine.flush();
        state.audioEngine.start();
      }
      showToast("Radio Mode active");
    });
    document.getElementById("appModeAdsbBtn").addEventListener("click", async () => {
      await apiCmd("set_app_mode", { mode: "adsb" });
      showToast("ADS-B 1090 MHz Aircraft Radar active (2.0 MSps)");
    });
    document.getElementById("adsbRangeSelect").addEventListener("change", (e) => {
      state.adsbRangeNm = Number(e.target.value) || 100;
      if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
    });
    document.getElementById("adsbGainSlider").addEventListener("input", (e) => {
      const g = Number(e.target.value);
      document.getElementById("adsbGainVal").textContent = `${(g / 10).toFixed(1)} dB`;
      apiCmd("set_adsb_gain", { gain_tenth_db: g });
    });
    document.getElementById("adsbClearBtn").addEventListener("click", () => {
      state.selectedIcao = null;
      state.followIcao = false;
      apiCmd("clear_adsb");
    });

    // ADS-B View Mode Toggle: PPI Radar vs Dark Map
    document.getElementById("adsbModePpiBtn").addEventListener("click", () => setAdsbViewMode("ppi"));
    document.getElementById("adsbModeMapBtn").addEventListener("click", () => setAdsbViewMode("map"));

    // Home QTH Controls
    document.getElementById("adsbQthToggleBtn").addEventListener("click", () => {
      const form = document.getElementById("adsbQthForm");
      const opening = form.classList.contains("hidden");
      form.classList.toggle("hidden", !opening);
      if (opening && state.snap) {
        const lat = state.snap.home_lat;
        const lon = state.snap.home_lon;
        if (lat != null) document.getElementById("adsbQthLat").value = String(lat);
        if (lon != null) document.getElementById("adsbQthLon").value = String(lon);
        document.getElementById("adsbQthLat").focus();
      }
    });
    document.getElementById("adsbQthSaveBtn").addEventListener("click", async () => {
      const lat = Number(document.getElementById("adsbQthLat").value);
      const lon = Number(document.getElementById("adsbQthLon").value);
      if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
        showToast("Enter valid Lat (-90..90) and Lon (-180..180)");
        return;
      }
      const r = await apiCmd("set_home_location", { lat, lon });
      if (r.ok) {
        state.mapCenterLat = lat;
        state.mapCenterLon = lon;
        state.mapInitialized = true;
        document.getElementById("adsbQthForm").classList.add("hidden");
        showToast(`Home QTH saved (${lat.toFixed(4)}, ${lon.toFixed(4)})`);
      }
    });
    document.getElementById("adsbQthClearBtn").addEventListener("click", async () => {
      await apiCmd("set_home_location", { lat: null, lon: null });
      document.getElementById("adsbQthLat").value = "";
      document.getElementById("adsbQthLon").value = "";
      document.getElementById("adsbQthForm").classList.add("hidden");
      showToast("Home QTH cleared");
    });

    // Emergency Squawk Track Button
    document.getElementById("adsbEmergencyFocusBtn").addEventListener("click", () => {
      if (!state.adsbEmergencyIcao) return;
      state.selectedIcao = state.adsbEmergencyIcao;
      state.followIcao = true;
      setAdsbViewMode("map");
      state.lastAdsbHash = "";
      if (state.snap) updateAdsbView(state.snap);
    });

    // 1-Click Airband AM Crossover Bar
    document.querySelectorAll(".airband-quick-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const freqHz = Number(btn.dataset.freq);
        if (!freqHz) return;
        const r = await apiCmd("tune_airband_quick", { freq_hz: freqHz });
        if (state.audioEngine) {
          state.audioEngine.flush();
          state.audioEngine.start();
        }
        if (r.ok) {
          showToast(`Airband AM: ${(freqHz / 1e6).toFixed(3)} MHz`);
        }
      });
    });

    // Dark Map Overlay Controls (Zoom, Center, Follow)
    document.getElementById("mapZoomInBtn").addEventListener("click", () => {
      state.mapZoom = Math.min(13, state.mapZoom + 1);
      if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
    });
    document.getElementById("mapZoomOutBtn").addEventListener("click", () => {
      state.mapZoom = Math.max(4, state.mapZoom - 1);
      if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
    });
    document.getElementById("mapCenterBtn").addEventListener("click", () => {
      state.followIcao = false;
      const adsb = state.snap && state.snap.adsb;
      const hLat = state.snap && state.snap.home_lat != null ? state.snap.home_lat : (adsb ? adsb.home_lat : null);
      const hLon = state.snap && state.snap.home_lon != null ? state.snap.home_lon : (adsb ? adsb.home_lon : null);
      if (hLat != null && hLon != null) {
        state.mapCenterLat = hLat;
        state.mapCenterLon = hLon;
      } else if (adsb && adsb.aircraft) {
        const pos = adsb.aircraft.filter((a) => a.lat != null && a.lon != null);
        if (pos.length) {
          state.mapCenterLat = pos.reduce((s, a) => s + a.lat, 0) / pos.length;
          state.mapCenterLon = pos.reduce((s, a) => s + a.lon, 0) / pos.length;
        }
      }
      if (adsb) drawAdsbCanvas(adsb);
    });
    document.getElementById("mapFollowBtn").addEventListener("click", () => {
      if (!state.selectedIcao) {
        showToast("Select an aircraft first to lock follow");
        return;
      }
      state.followIcao = !state.followIcao;
      state.lastAdsbHash = "";
      if (state.snap) updateAdsbView(state.snap);
    });

    // Search, Sort, Export CSV/GeoJSON, SBS-1 :30003 Toggle
    document.getElementById("adsbSearchInput").addEventListener("input", (e) => {
      state.adsbSearch = e.target.value;
      state.lastAdsbHash = "";
      if (state.snap) updateAdsbView(state.snap);
    });
    document.querySelectorAll(".adsb-data-table th.sortable").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        if (state.adsbSortKey === k) {
          state.adsbSortDir = -state.adsbSortDir;
        } else {
          state.adsbSortKey = k;
          state.adsbSortDir = k === "flight" || k === "dist" || k === "age" ? 1 : -1;
        }
        updateAdsbSortHeaders();
        state.lastAdsbHash = "";
        if (state.snap) updateAdsbView(state.snap);
      });
    });
    updateAdsbSortHeaders();

    const triggerDownload = (filename, content, mime) => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([content], { type: mime }));
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    };
    document.getElementById("adsbExportCsvBtn").addEventListener("click", async () => {
      const r = await apiCmd("export_adsb", { format: "csv" });
      if (r.ok && r.content != null) {
        triggerDownload(r.filename || "sdrad_adsb.csv", r.content, "text/csv");
        showToast(`Exported ${r.filename || "CSV"}`);
      }
    });
    document.getElementById("adsbExportGeoBtn").addEventListener("click", async () => {
      const r = await apiCmd("export_adsb", { format: "geojson" });
      if (r.ok && r.content != null) {
        triggerDownload(r.filename || "sdrad_adsb.geojson", r.content, "application/geo+json");
        showToast(`Exported ${r.filename || "GeoJSON"}`);
      }
    });
    document.getElementById("adsbSbsBtn").addEventListener("click", async () => {
      const next = !(state.snap && state.snap.adsb_sbs_enabled);
      const r = await apiCmd("set_sbs_enabled", { enabled: next });
      if (r.ok) {
        showToast(r.enabled ? `SBS-1 TCP server listening on localhost:${r.port || 30003}` : "SBS-1 TCP server stopped");
      }
    });

    // Radar / Dark Map Canvas Interaction (Click-to-Select, Drag-to-Pan, Wheel-to-Zoom)
    const radarCanvas = document.getElementById("radarCanvas");
    radarCanvas.addEventListener("mousedown", (e) => {
      if (state.adsbViewMode !== "map") return;
      state.mapDragging = true;
      state.mapDragMoved = false;
      state.mapDragStartX = e.clientX;
      state.mapDragStartY = e.clientY;
      radarCanvas.classList.add("map-grabbing");
    });
    window.addEventListener("mousemove", (e) => {
      if (!state.mapDragging || state.adsbViewMode !== "map") return;
      const dx = e.clientX - state.mapDragStartX;
      const dy = e.clientY - state.mapDragStartY;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) state.mapDragMoved = true;
      state.mapDragStartX = e.clientX;
      state.mapDragStartY = e.clientY;
      state.followIcao = false;
      const z = Math.max(4, Math.min(13, Math.round(state.mapZoom)));
      const cw = latLonToWorldPx(state.mapCenterLat, state.mapCenterLon, z);
      const next = worldPxToLatLon(cw.x - dx, cw.y - dy, z);
      state.mapCenterLat = next.lat;
      state.mapCenterLon = next.lon;
      state.mapInitialized = true;
      if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
    });
    window.addEventListener("mouseup", () => {
      if (state.mapDragging) {
        state.mapDragging = false;
        radarCanvas.classList.remove("map-grabbing");
      }
    });
    radarCanvas.addEventListener("wheel", (e) => {
      if (state.adsbViewMode !== "map") return;
      e.preventDefault();
      state.mapZoom = Math.max(4, Math.min(13, state.mapZoom + (e.deltaY < 0 ? 1 : -1)));
      if (state.snap && state.snap.adsb) drawAdsbCanvas(state.snap.adsb);
    }, { passive: false });
    radarCanvas.addEventListener("click", (e) => {
      if (state.mapDragMoved) {
        state.mapDragMoved = false;
        return;
      }
      const r = e.target.getBoundingClientRect();
      const x = e.clientX - r.left;
      const y = e.clientY - r.top;
      let best = null;
      let bestDist = 24;
      for (const pt of state.radarAircraftPts) {
        const d = Math.hypot(pt.x - x, pt.y - y);
        if (d < bestDist) {
          bestDist = d;
          best = pt.icao;
        }
      }
      if (best) {
        state.selectedIcao = best;
        state.lastAdsbHash = "";
        if (state.snap) updateAdsbView(state.snap);
      }
    });

    document.getElementById("quickTuneForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = document.getElementById("quickTuneInput");
      const q = inp.value.trim();
      if (!q) return;
      const res = await apiCmd("quick_tune", { query: q });
      if (res.ok) {
        inp.value = "";
        showToast(`Tuned: ${res.label}`);
      } else {
        showToast(res.label || "Unrecognized frequency");
      }
    });

    document.getElementById("stepDownBtn").addEventListener("click", () => apiCmd("step_freq", { steps: -1, step_hz: getCustomStep() }));
    document.getElementById("stepUpBtn").addEventListener("click", () => apiCmd("step_freq", { steps: 1, step_hz: getCustomStep() }));
    document.getElementById("seekDownBtn").addEventListener("click", () => apiCmd("seek", { direction: "down" }));
    document.getElementById("seekUpBtn").addEventListener("click", () => apiCmd("seek", { direction: "up" }));
    document.getElementById("recBtn").addEventListener("click", async () => {
      const r = await apiCmd("toggle_record");
      if (!r.recording && r.filename) showToast(`Saved ${r.filename}`);
    });
    document.getElementById("replayBtn").addEventListener("click", async () => {
      const r = await apiCmd("replay_10s");
      if (!r.ok) showToast("Buffer warming up — wait a few seconds");
    });
    document.getElementById("clipBtn").addEventListener("click", async () => {
      const r = await apiCmd("save_clip", { seconds: 15 });
      showToast(r.ok ? `Saved clip: ${r.filename}` : "No buffered audio yet");
    });
    document.getElementById("stereoBtn").addEventListener("click", () =>
      apiCmd("set_stereo_fm", { enabled: !(state.snap && state.snap.stereo_fm) })
    );
    document.getElementById("nrBtn").addEventListener("click", () =>
      apiCmd("set_noise_reduction", { enabled: !(state.snap && state.snap.noise_reduction) })
    );

    document.getElementById("autoModeBtn").addEventListener("click", () => apiCmd("set_mode", { auto_mode: true }));
    document.querySelectorAll(".mode-btn").forEach((b) =>
      b.addEventListener("click", () => {
        const payload = { mode: b.dataset.mode };
        if (b.dataset.mode === "WFM") payload.stereo_fm = b.dataset.stereo === "true";
        apiCmd("set_mode", payload);
      })
    );

    document.getElementById("volSlider").addEventListener("input", (e) =>
      apiCmd("set_volume", { volume: Number(e.target.value) / 100 })
    );
    document.getElementById("muteBtn").addEventListener("click", () =>
      apiCmd("set_muted", { muted: !(state.snap && state.snap.muted) })
    );

    document.getElementById("sqAutoCb").addEventListener("change", (e) => {
      const auto = e.target.checked;
      document.getElementById("sqSlider").disabled = auto;
      apiCmd("set_squelch", { auto, snr_db: Number(document.getElementById("sqSlider").value) });
    });
    document.getElementById("sqSlider").addEventListener("input", (e) =>
      apiCmd("set_squelch", { auto: false, snr_db: Number(e.target.value) })
    );

    document.getElementById("rfAutoCb").addEventListener("change", (e) => {
      const auto = e.target.checked;
      document.getElementById("rfSlider").disabled = auto;
      apiCmd("set_rf_gain", { auto, gain_tenth_db: Number(document.getElementById("rfSlider").value) });
    });
    document.getElementById("rfSlider").addEventListener("input", (e) =>
      apiCmd("set_rf_gain", { auto: false, gain_tenth_db: Number(e.target.value) })
    );

    // Rotary Dial drag & wheel
    const dial = document.getElementById("dialCanvas");
    dial.addEventListener("wheel", (e) => {
      e.preventDefault();
      const dir = e.deltaY < 0 ? 1 : -1;
      state.dialAngle += dir * 0.28;
      drawDial();
      apiCmd("step_freq", { steps: dir, step_hz: getCustomStep() });
    }, { passive: false });

    dial.addEventListener("mousedown", (e) => {
      state.draggingDial = true;
      const r = dial.getBoundingClientRect();
      state.lastDialAngle = Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2));
    });
    window.addEventListener("mousemove", (e) => {
      if (!state.draggingDial) return;
      const r = dial.getBoundingClientRect();
      const ang = Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2));
      let delta = ang - state.lastDialAngle;
      if (delta > Math.PI) delta -= Math.PI * 2;
      if (delta < -Math.PI) delta += Math.PI * 2;
      if (Math.abs(delta) >= 0.22) {
        const steps = delta > 0 ? 1 : -1;
        state.dialAngle += delta;
        state.lastDialAngle = ang;
        drawDial();
        apiCmd("step_freq", { steps, step_hz: getCustomStep() });
      }
    });
    window.addEventListener("mouseup", () => { state.draggingDial = false; });

    // Spectrum click-to-tune, hover & wheel
    const spec = document.getElementById("spectrumCanvas");
    const xToFreq = (clientX) => {
      if (!state.snap) return null;
      const r = spec.getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
      const fs = state.snap.sample_rate_hz || 1920000;
      return Math.round(state.snap.hw_center_hz - fs * 0.5 + frac * fs);
    };
    spec.addEventListener("click", (e) => {
      const f = xToFreq(e.clientX);
      if (f) apiCmd("tune", { freq_hz: f });
    });
    spec.addEventListener("mousemove", (e) => { state.hoverFreqHz = xToFreq(e.clientX); });
    spec.addEventListener("mouseleave", () => { state.hoverFreqHz = null; });
    spec.addEventListener("wheel", (e) => {
      e.preventDefault();
      apiCmd("step_freq", { steps: e.deltaY < 0 ? 1 : -1, step_hz: getCustomStep() });
    }, { passive: false });

    // Scanner controls
    document.getElementById("scanBtn").addEventListener("click", () => {
      if (state.snap && state.snap.scanner_state !== "IDLE") {
        apiCmd("scan_stop");
      } else {
        apiCmd("scan_start", {
          source_mode: document.getElementById("scanSourceSelect").value,
          start_mhz: Number(document.getElementById("customStartMhz").value),
          end_mhz: Number(document.getElementById("customEndMhz").value),
          custom_mode: document.getElementById("customModeSelect").value,
        });
      }
    });
    document.getElementById("scanSourceSelect").addEventListener("change", (e) =>
      document.getElementById("customRangeRow").classList.toggle("hidden", e.target.value !== "custom")
    );
    document.getElementById("holdBtn").addEventListener("click", () => apiCmd("scan_hold"));
    document.getElementById("nextBtn").addEventListener("click", () => apiCmd("scan_next"));
    document.getElementById("lockoutBtn").addEventListener("click", () => apiCmd("scan_lockout"));
    document.getElementById("clearLockoutsBtn").addEventListener("click", () => apiCmd("clear_lockouts"));
    document.getElementById("hangInput").addEventListener("change", (e) =>
      apiCmd("set_hang_time", { sec: Number(e.target.value) })
    );
    document.getElementById("autoRecCb").addEventListener("change", (e) =>
      apiCmd("set_auto_record", { enabled: e.target.checked })
    );

    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
        if (btn.dataset.tab === "logs") refreshLogs();
      });
    });

    document.getElementById("refreshLogsBtn").addEventListener("click", refreshLogs);
    document.getElementById("clearLogsBtn").addEventListener("click", async () => {
      await apiCmd("clear_logs");
      refreshLogs();
    });
    document.getElementById("copyDiagBtn").addEventListener("click", async () => {
      const data = await refreshLogs();
      const s = state.snap || {};
      const lines = [
        `SDRad v0.0.1-alpha Diagnostics (${new Date().toISOString()})`,
        `Device: ${s.device_label || "?"} | Freq: ${s.freq_mhz || "?"} MHz ${s.mode || "?"}`,
        `Gain: ${s.gain_auto ? "AUTO" : `${((s.gain_tenth_db || 0) / 10).toFixed(1)} dB`} | Squelch: ${s.squelch_auto ? `Auto (+${s.effective_squelch_db} dB)` : `${s.squelch_snr_db} dB`}`,
        `Audio: ${JSON.stringify(state.audioEngine ? state.audioEngine.lastStats : {})}`,
        `Log File: ${(data && data.log_file) || ""}`,
        "--- Recent Logs ---",
        ...((data && data.entries) || []).slice(-40).map((e) => `${e.ts} [${e.level}] ${e.source}: ${e.message}`),
      ];
      try {
        await navigator.clipboard.writeText(lines.join("\n"));
        showToast("Copied diagnostics to clipboard");
      } catch (_) {
        showToast("Saved in log file (clipboard unavailable)");
      }
    });

    // Presets & World Presets
    document.getElementById("savePresetBtn").addEventListener("click", async () => {
      const r = await apiCmd("save_preset");
      if (r.ok && r.preset) showToast(`Saved preset: ${r.preset.name}`);
    });
    document.getElementById("importPresetsBtn").addEventListener("click", () =>
      document.getElementById("importFileInput").click()
    );
    document.getElementById("importFileInput").addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const content = await file.text();
      const r = await apiCmd("import_presets_text", { filename: file.name, content });
      showToast(r.ok ? `Imported ${r.added} presets` : "Import failed");
      e.target.value = "";
    });
    document.getElementById("exportPresetsBtn").addEventListener("click", async () => {
      const r = await apiCmd("export_presets_csv");
      if (r.ok && r.csv) {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([r.csv], { type: "text/csv" }));
        a.download = "sdrad-presets-chirp.csv";
        a.click();
        showToast("Exported CHIRP CSV");
      }
    });

    document.getElementById("worldSearch").addEventListener("input", renderWorldPresets);
    document.getElementById("worldCatFilter").addEventListener("change", renderWorldPresets);
    document.getElementById("loadRegionPackBtn").addEventListener("click", async () => {
      const rid = document.getElementById("regionSelect").value;
      const r = await apiCmd("load_region_pack", { region_id: rid });
      showToast(`Added ${r.added || 0} starter presets for region`);
    });

    document.getElementById("ctcssSelect").addEventListener("change", (e) =>
      apiCmd("set_ctcss", { tone_hz: Number(e.target.value) })
    );
    document.getElementById("clearDecodedBtn").addEventListener("click", () => apiCmd("clear_decoded"));

    // SDR & Region selectors
    document.getElementById("refreshSdrBtn").addEventListener("click", async () => {
      showToast("Scanning receivers...");
      const r = await apiCmd("refresh_sdrs");
      if (r.devices) renderDevices(r.devices, state.snap ? state.snap.sdr_uri : "");
      showToast(`Found ${(r.devices || []).length} sources`);
    });
    document.getElementById("sdrSelect").addEventListener("change", async (e) => {
      const uri = e.target.value;
      if (uri === "__custom_soapy__") {
        openHwSettingsModal();
        renderDevices(state.devices, state.snap ? state.snap.sdr_uri : "");
        return;
      }
      const r = await apiCmd("select_sdr", { uri });
      if (r.devices) renderDevices(r.devices, uri);
      showToast(r.ok ? `Connected: ${r.message}` : `Failed: ${r.message}`);
    });
    document.getElementById("regionSelect").addEventListener("change", async (e) => {
      const r = await apiCmd("select_region", { region_id: e.target.value });
      if (r.bands) {
        state.bands = r.bands;
        renderBands();
      }
    });

    // Simple View & Hardware Settings Modal
    document.getElementById("simpleViewBtn").addEventListener("click", (e) => {
      const app = document.getElementById("app");
      app.classList.toggle("simple-view");
      e.target.classList.toggle("active", app.classList.contains("simple-view"));
    });

    const modal = document.getElementById("hwModal");
    const openHwSettingsModal = () => {
      renderDevices(state.devices, state.snap ? state.snap.sdr_uri : "");
      if (state.snap && state.snap.hw_settings) {
        const hw = state.snap.hw_settings;
        document.getElementById("hwSampleRate").value = String(hw.sample_rate_hz);
        document.getElementById("hwGainAuto").checked = !!hw.gain_auto;
        document.getElementById("hwGainSlider").value = String(hw.gain_tenth_db);
        document.getElementById("hwGainSlider").disabled = !!hw.gain_auto;
        document.getElementById("hwGainVal").textContent = hw.gain_auto
          ? "AGC"
          : `${(hw.gain_tenth_db / 10).toFixed(1)} dB`;
        document.getElementById("hwPpm").value = String(hw.ppm);
        document.getElementById("hwDirectSamp").value = String(hw.direct_sampling);
        document.getElementById("hwUpconvMhz").value = String(Math.round(hw.upconverter_offset_hz / 1e6));
        document.getElementById("hwDeemph").value = String(hw.deemphasis_us);
        document.getElementById("hwBiasTee").checked = !!hw.bias_tee;
        document.getElementById("hwRtlTcpAddr").value = hw.rtltcp_address || "127.0.0.1:1234";
        document.getElementById("hwSoapyArgs").value = hw.custom_soapy_args || "";
      }
      modal.showModal();
    };
    document.getElementById("hwSettingsBtn").addEventListener("click", openHwSettingsModal);
    document.getElementById("deviceStatusBtn").addEventListener("click", openHwSettingsModal);
    document.getElementById("hfResetBtn").addEventListener("click", async () => {
      await apiCmd("reset_device_defaults");
      showToast("Reset to normal tuner (optimal auto-detected defaults)");
    });
    document.getElementById("resetHwDefaultsBtn").addEventListener("click", async () => {
      await apiCmd("reset_device_defaults");
      modal.close();
      showToast("Applied optimal auto-detected defaults for your SDR");
    });
    document.getElementById("hwRescanBtn").addEventListener("click", async () => {
      showToast("Scanning receivers...");
      const r = await apiCmd("refresh_sdrs");
      if (r.devices) renderDevices(r.devices, state.snap ? state.snap.sdr_uri : "");
      showToast(`Found ${(r.devices || []).length} sources`);
    });
    document.getElementById("hwConnectRtlTcpBtn").addEventListener("click", async () => {
      const addr = document.getElementById("hwRtlTcpAddr").value.trim();
      if (!addr) return;
      const uri = addr.startsWith("rtltcp://") ? addr : `rtltcp://${addr}`;
      const r = await apiCmd("select_sdr", { uri });
      if (r.devices) renderDevices(r.devices, uri);
      showToast(r.ok ? `Connected: ${r.message}` : `Failed: ${r.message}`);
    });
    document.getElementById("hwConnectSoapyBtn").addEventListener("click", async () => {
      const args = document.getElementById("hwSoapyArgs").value.trim();
      if (!args) return;
      const uri = args.startsWith("soapy:") ? args : `soapy:${args}`;
      const r = await apiCmd("select_sdr", { uri });
      if (r.devices) renderDevices(r.devices, uri);
      showToast(r.ok ? `Connected: ${r.message}` : `Failed: ${r.message}`);
    });
    document.getElementById("hwGainAuto").addEventListener("change", (e) => {
      const auto = e.target.checked;
      document.getElementById("hwGainSlider").disabled = auto;
      document.getElementById("hwGainVal").textContent = auto
        ? "AGC"
        : `${(Number(document.getElementById("hwGainSlider").value) / 10).toFixed(1)} dB`;
    });
    document.getElementById("hwGainSlider").addEventListener("input", (e) => {
      document.getElementById("hwGainVal").textContent = `${(Number(e.target.value) / 10).toFixed(1)} dB`;
    });
    document.getElementById("closeHwModal").addEventListener("click", () => modal.close());
    document.getElementById("cancelHwBtn").addEventListener("click", () => modal.close());
    document.getElementById("hamItUpBtn").addEventListener("click", () => { document.getElementById("hwUpconvMhz").value = "125"; });
    document.getElementById("upconvOffBtn").addEventListener("click", () => { document.getElementById("hwUpconvMhz").value = "0"; });
    document.getElementById("hwForm").addEventListener("submit", async () => {
      const chosenUri = document.getElementById("hwDeviceSelect").value;
      if (chosenUri && state.snap && chosenUri !== state.snap.sdr_uri) {
        const r = await apiCmd("select_sdr", { uri: chosenUri });
        if (r.devices) renderDevices(r.devices, chosenUri);
      }
      await apiCmd("apply_hw_settings", {
        gain_auto: document.getElementById("hwGainAuto").checked,
        gain_tenth_db: Number(document.getElementById("hwGainSlider").value),
        sample_rate_hz: Number(document.getElementById("hwSampleRate").value),
        ppm: Number(document.getElementById("hwPpm").value),
        direct_sampling: Number(document.getElementById("hwDirectSamp").value),
        upconverter_offset_hz: Number(document.getElementById("hwUpconvMhz").value) * 1e6,
        deemphasis_us: Number(document.getElementById("hwDeemph").value),
        bias_tee: document.getElementById("hwBiasTee").checked,
      });
      showToast("Device settings applied");
    });

    // Global Keyboard Shortcuts
    window.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === ",") {
        e.preventDefault();
        openHwSettingsModal();
        return;
      }
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "/") {
        e.preventDefault();
        document.getElementById("quickTuneInput").focus();
      } else if (e.key === "ArrowLeft") {
        apiCmd("step_freq", { steps: e.shiftKey ? -10 : -1, step_hz: getCustomStep() });
      } else if (e.key === "ArrowRight") {
        apiCmd("step_freq", { steps: e.shiftKey ? 10 : 1, step_hz: getCustomStep() });
      } else if (e.key === "ArrowUp") {
        apiCmd("step_channel", { delta: 1 });
      } else if (e.key === "ArrowDown") {
        apiCmd("step_channel", { delta: -1 });
      } else if (e.key.toLowerCase() === "s") {
        document.getElementById("scanBtn").click();
      } else if (e.key.toLowerCase() === "n") {
        apiCmd("scan_next");
      } else if (e.key.toLowerCase() === "l") {
        apiCmd("scan_lockout");
      } else if (e.key.toLowerCase() === "r") {
        document.getElementById("replayBtn").click();
      } else if (e.key.toLowerCase() === "v") {
        document.getElementById("nrBtn").click();
      } else if (e.key.toLowerCase() === "m") {
        document.getElementById("muteBtn").click();
      } else if (e.key === " ") {
        e.preventDefault();
        if (state.snap && state.snap.scanner_state !== "IDLE") apiCmd("scan_hold");
        else document.getElementById("muteBtn").click();
      }
    });
  }

  // --- Bootstrap & SSE Connection ---
  async function init() {
    drawDial();
    wireUi();
    const res = await fetch("/api/bootstrap");
    const data = await res.json();
    state.regions = data.regions || [];
    state.bands = data.bands || [];
    state.worldPresets = data.world_presets || [];
    state.ctcssTones = data.ctcss_tones || [];

    const regSel = document.getElementById("regionSelect");
    regSel.innerHTML = "";
    for (const r of state.regions) {
      const opt = document.createElement("option");
      opt.value = r.id;
      opt.textContent = r.label;
      if (data.snapshot && r.id === data.snapshot.region_id) opt.selected = true;
      regSel.appendChild(opt);
    }

    const catSel = document.getElementById("worldCatFilter");
    const cats = [...new Set(state.worldPresets.map((w) => w.category))].sort();
    for (const c of cats) {
      const opt = document.createElement("option");
      opt.value = c;
      opt.textContent = c;
      catSel.appendChild(opt);
    }

    const ctcssSel = document.getElementById("ctcssSelect");
    for (const t of state.ctcssTones) {
      const opt = document.createElement("option");
      opt.value = String(t);
      opt.textContent = `${t.toFixed(1)} Hz`;
      ctcssSel.appendChild(opt);
    }

    renderDevices(data.devices || [], data.snapshot ? data.snapshot.sdr_uri : "");
    renderBands();
    renderWorldPresets();
    if (data.snapshot) applySnapshot(data.snapshot);

    // Start real-time 48 kHz Stereo Drift-Locked WebAudio stream
    state.audioEngine = new StereoPcmPlayer((stats, hadNewUnderrun) => {
      document.getElementById("audioStatus").textContent =
        `Audio: 48 kHz Stereo • Buf ${stats.bufMs}ms • Underruns ${stats.underruns}`;
      if (hadNewUnderrun) {
        reportFrontendLog("WARNING", "webaudio", `Audio buffer underrun (total=${stats.underruns}, buf=${stats.bufMs}ms)`);
      }
    });
    state.audioEngine.start();
    window.addEventListener("pointerdown", () => state.audioEngine.start(), { once: true });
    reportFrontendLog("INFO", "electron", `Renderer ready (${(window.sdradDesktop && window.sdradDesktop.platform) || "web"})`);

    // Connect live telemetry SSE stream
    const es = new EventSource("/api/events");
    es.onmessage = (ev) => {
      try {
        applySnapshot(JSON.parse(ev.data));
      } catch (_) {
        // Ignore malformed frame
      }
    };
  }

  init().catch((err) => {
    document.getElementById("deviceStatus").textContent = `Startup error: ${err.message}`;
  });
})();
