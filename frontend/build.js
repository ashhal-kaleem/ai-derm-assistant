#!/usr/bin/env node
// The Vercel project's Build Command is overridden to `node build.js` (from
// the previous static build), so this stays as a thin wrapper around the Vite
// build. `npm run build` does the same thing directly; either entry point
// produces dist/. The API base URL comes from the environment — see
// vite.config.js, which refuses a production build without it.

import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.dirname(fileURLToPath(import.meta.url));
const viteBin = path.join(root, "node_modules", "vite", "bin", "vite.js");

const result = spawnSync(process.execPath, [viteBin, "build"], {
  cwd: root,
  stdio: "inherit",
  env: process.env,
});

process.exit(result.status ?? 1);
