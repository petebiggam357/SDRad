"use strict";

const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("sdradDesktop", {
  version: "0.0.1-alpha",
  platform: process.platform,
});
