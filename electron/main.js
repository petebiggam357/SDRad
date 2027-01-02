"use strict";

const { app, BrowserWindow, dialog, nativeImage } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

app.setName("SDRad");
if (typeof app.setDesktopName === "function") {
  app.setDesktopName("sdrad.desktop");
}
app.commandLine.appendSwitch("class", "sdrad");

// Allow WebAudio 48 kHz Stereo AudioWorklet to play immediately on launch without a manual click
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");

const IS_PACKAGED = app.isPackaged;
const REPO_ROOT = IS_PACKAGED ? process.resourcesPath : path.resolve(__dirname, "..");

let mainWindow = null;
let pyProc = null;
let quitting = false;

function findPythonCommand() {
  if (process.env.SDRAD_PYTHON) {
    return { cmd: process.env.SDRAD_PYTHON, baseArgs: [] };
  }
  const venvPy =
    process.platform === "win32"
      ? path.join(REPO_ROOT, ".venv", "Scripts", "python.exe")
      : path.join(REPO_ROOT, ".venv", "bin", "python3");
  if (fs.existsSync(venvPy)) {
    return { cmd: venvPy, baseArgs: [] };
  }
  if (process.platform === "win32") {
    return { cmd: "py", baseArgs: ["-3"] };
  }
  return { cmd: "python3", baseArgs: [] };
}

function forwardCliArgs() {
  const out = [];
  const argv = process.argv.slice(1);
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--demo" || a === "--host-audio" || a === "--scan") {
      out.push(a);
    } else if (
      (a === "--sdr" || a === "--region" || a === "--band" || a === "--freq" || a === "--port") &&
      i + 1 < argv.length
    ) {
      out.push(a, argv[++i]);
    }
  }
  return out;
}

function startPythonBackend() {
  return new Promise((resolve, reject) => {
    const { cmd, baseArgs } = findPythonCommand();
    const args = [...baseArgs, "-m", "sdrad.server", "--port", "0", ...forwardCliArgs()];
    const env = {
      ...process.env,
      OPENBLAS_NUM_THREADS: process.env.OPENBLAS_NUM_THREADS || "1",
      OMP_NUM_THREADS: process.env.OMP_NUM_THREADS || "1",
      MKL_NUM_THREADS: process.env.MKL_NUM_THREADS || "1",
      PYTHONPATH: process.env.PYTHONPATH
        ? `${REPO_ROOT}${path.delimiter}${process.env.PYTHONPATH}`
        : REPO_ROOT,
    };

    const proc = spawn(cmd, args, { cwd: REPO_ROOT, env, stdio: ["ignore", "pipe", "pipe"] });
    pyProc = proc;

    let settled = false;
    let buf = "";
    let stderrTail = "";

    const timeout = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error(`Timed out waiting for SDRad Python radio engine.\n${stderrTail}`));
      }
    }, 15000);

    proc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf-8");
      const lines = buf.split(/\r?\n/);
      buf = lines.pop() || "";
      for (const line of lines) {
        const match = line.match(/^SDRAD_READY\s+(http:\/\/[^\s]+)/);
        if (match && !settled) {
          settled = true;
          clearTimeout(timeout);
          resolve(match[1]);
        }
      }
    });

    proc.stderr.on("data", (chunk) => {
      const txt = chunk.toString("utf-8");
      stderrTail = (stderrTail + txt).slice(-2000);
      process.stderr.write(txt);
    });

    proc.on("error", (err) => {
      if (!settled) {
        settled = true;
        clearTimeout(timeout);
        reject(err);
      }
    });

    proc.on("exit", (code) => {
      pyProc = null;
      if (!settled) {
        settled = true;
        clearTimeout(timeout);
        reject(new Error(`SDRad engine exited early (code ${code}).\n${stderrTail}`));
      } else if (!quitting && mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.close();
      }
    });
  });
}

function stopPythonBackend() {
  quitting = true;
  if (pyProc && !pyProc.killed) {
    try {
      pyProc.kill("SIGTERM");
    } catch (_) {
      // Ignore already exited
    }
  }
}

async function createWindow() {
  let apiBase;
  try {
    apiBase = await startPythonBackend();
  } catch (err) {
    dialog.showErrorBox(
      "SDRad Engine Failed to Start",
      `Could not start the Python RF/DSP backend:\n\n${err.message}\n\nEnsure Python 3.10+ with numpy and scipy is installed.`
    );
    app.quit();
    return;
  }

  const iconCandidates = [
    path.join(REPO_ROOT, "assets", "icon.png"),
    path.join(__dirname, "..", "assets", "icon.png"),
  ];
  const iconPath = iconCandidates.find((p) => fs.existsSync(p));
  const appIcon = iconPath ? nativeImage.createFromPath(iconPath) : undefined;
  if (process.platform === "darwin" && app.dock && appIcon && !appIcon.isEmpty()) {
    app.dock.setIcon(appIcon);
  }

  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 960,
    minHeight: 620,
    title: "SDRad v0.0.1-alpha — Multi-SDR Radio & World Chatter Scanner",
    icon: appIcon && !appIcon.isEmpty() ? appIcon : iconPath,
    backgroundColor: "#0e141d",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  if (process.platform === "linux" && appIcon && !appIcon.isEmpty() && typeof mainWindow.setIcon === "function") {
    mainWindow.setIcon(appIcon);
  }

  await mainWindow.loadURL(`${apiBase}/index.html`);

  mainWindow.webContents.on("render-process-gone", (_ev, details) => {
    process.stderr.write(`[SDRad Electron] Renderer exited: ${details.reason}\n`);
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

app.whenReady().then(createWindow);

app.on("before-quit", () => {
  stopPythonBackend();
});

app.on("window-all-closed", () => {
  stopPythonBackend();
  app.quit();
});
