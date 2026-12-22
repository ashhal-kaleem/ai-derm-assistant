#!/usr/bin/env node
// Copies the static site into dist/ and fills in the API base URL.
//
// The repository carries no hostname, so the deployed site is the only place the
// real backend URL exists. Nothing here needs a framework: this is a copy and a
// single substitution on the assignment line in config.js.

const fs = require("fs");
const path = require("path");

const ROOT = __dirname;
const OUT = path.join(ROOT, "dist");
const PLACEHOLDER = "__API_BASE_URL__";

const apiBaseUrl = (process.env.DERMASSIST_API_BASE_URL || "").trim();

function copyDir(from, to) {
  fs.mkdirSync(to, { recursive: true });
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    if (entry.name === "dist" || entry.name === "node_modules") continue;
    if (entry.name.startsWith(".")) continue;
    if (entry.name === "build.js" || entry.name === "package.json") continue;
    const src = path.join(from, entry.name);
    const dest = path.join(to, entry.name);
    if (entry.isDirectory()) copyDir(src, dest);
    else fs.copyFileSync(src, dest);
  }
}

function fillConfig() {
  const configPath = path.join(OUT, "config.js");
  const source = fs.readFileSync(configPath, "utf8");
  const value = apiBaseUrl || (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000");
  fs.writeFileSync(configPath, source.split(PLACEHOLDER).join(value));
  if (!value) {
    console.warn(
      "WARNING: DERMASSIST_API_BASE_URL is empty. The built site will show a " +
        "configuration error instead of calling the API."
    );
  }
}

fs.rmSync(OUT, { recursive: true, force: true });
copyDir(ROOT, OUT);
fillConfig();

const files = fs.readdirSync(OUT);
console.log(`Built ${files.length} entries into dist/`);
console.log(`API base URL: ${apiBaseUrl ? apiBaseUrl : "(unset)"}`);
