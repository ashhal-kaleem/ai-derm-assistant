// Generates the PWA icons ("Scan the Spot": lesion blob inside camera
// focus brackets) as PNGs at build time. The repo push path is text-only,
// so the artwork lives here as pixel maths instead of binary files.
// Runs from the Vite plugin in vite.config.js (the Vercel build does
// not run npm lifecycle hooks); output goes to public/icons/ (gitignored
// build artefacts, copied into dist by Vite like any public file).
import { deflateSync } from "node:zlib";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { fileURLToPath } from "node:url";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "icons");

// ---- tiny PNG encoder (RGBA, filter 0) ----
const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
}
function encodePng(size, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const raw = Buffer.alloc(size * (size * 4 + 1));
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    rgba.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4);
  }
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

// ---- artwork ----
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const clamp01 = (v) => Math.min(1, Math.max(0, v));

// Irregular lesion outline: radius wobbles with angle (same family of
// harmonics as the approved reference render).
function blobRadius(angle, R, seed) {
  const h = [
    [0.9, seed * 1.7, 2],
    [0.6, seed * 2.9, 3],
    [0.45, seed * 4.3, 5],
  ];
  let w = 0;
  for (const [amp, phase, k] of h) w += amp * Math.sin(k * angle + phase);
  return R * (1 + (0.16 * w) / 2.2);
}
function inBlob(u, v, R, seed) {
  const dx = u - 0.5;
  const dy = v - 0.5;
  return Math.hypot(dx, dy) < blobRadius(Math.atan2(dy, dx), R, seed);
}
// Deterministic speckles inside the lesion.
const SPECKLES = (() => {
  let s = 42;
  const rnd = () => ((s = (s * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff);
  return Array.from({ length: 26 }, () => {
    const a = rnd() * Math.PI * 2;
    const r = 0.02 + rnd() * 0.115;
    return [0.5 + r * Math.cos(a), 0.5 + r * Math.sin(a) * 0.92, 0.006 + rnd() * 0.01];
  });
})();
function segDist(u, v, x1, y1, x2, y2) {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const t = clamp01(((u - x1) * dx + (v - y1) * dy) / (dx * dx + dy * dy));
  return Math.hypot(u - (x1 + t * dx), v - (y1 + t * dy));
}
const BRACKETS = (() => {
  const m = 0.17;
  const L = 0.17;
  const segs = [];
  for (const [x, y, dx, dy] of [
    [m, m, 1, 1],
    [1 - m, m, -1, 1],
    [m, 1 - m, 1, -1],
    [1 - m, 1 - m, -1, -1],
  ]) {
    segs.push([x, y, x + dx * L, y]);
    segs.push([x, y, x, y + dy * L]);
  }
  return segs;
})();

function pixel(u, v, scale) {
  // Background: deep green-ink vertical gradient + central glow.
  let col = mix([13, 20, 17], [27, 43, 36], v);
  const glow = Math.exp(-(((u - 0.5) ** 2 + (v - 0.5) ** 2) / 0.09));
  col = mix(col, [64, 110, 88], glow * 0.55);
  // Artwork coordinates (maskable icons shrink the art into the safe zone).
  const x = 0.5 + (u - 0.5) / scale;
  const y = 0.5 + (v - 0.5) / scale;
  if (x < -0.05 || x > 1.05 || y < -0.05 || y > 1.05) return col;
  // Lesion layers, outer to core.
  if (inBlob(x, y, 0.175, 7)) col = [138, 75, 42];
  if (inBlob(x, y, 0.13, 11)) col = [184, 120, 64];
  if (inBlob(x, y, 0.085, 5)) col = [92, 50, 32];
  for (const [sx, sy, sr] of SPECKLES) {
    if (Math.hypot(x - sx, y - sy) < sr) col = [70, 38, 24];
  }
  // Scan line through the lesion.
  if (Math.abs(y - 0.5) < 0.007 && x > 0.24 && x < 0.76) col = [240, 200, 110];
  // Camera focus brackets.
  for (const s of BRACKETS) {
    if (segDist(x, y, ...s) < 0.016) col = [127, 209, 185];
  }
  // AI sparkle, top right (concave 4-point star).
  const sx = Math.abs(x - 0.805) / 0.038;
  const sy = Math.abs(y - 0.115) / 0.038;
  if (Math.sqrt(sx) + Math.sqrt(sy) < 1) col = [240, 200, 110];
  return col;
}

function render(size, scale = 1) {
  const SS = 2; // 2x2 supersampling for smooth edges
  const rgba = Buffer.alloc(size * size * 4);
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      let r = 0, g = 0, b = 0;
      for (let j = 0; j < SS; j++) {
        for (let i = 0; i < SS; i++) {
          const c = pixel((px + (i + 0.5) / SS) / size, (py + (j + 0.5) / SS) / size, scale);
          r += c[0]; g += c[1]; b += c[2];
        }
      }
      const o = (py * size + px) * 4;
      rgba[o] = Math.round(r / (SS * SS));
      rgba[o + 1] = Math.round(g / (SS * SS));
      rgba[o + 2] = Math.round(b / (SS * SS));
      rgba[o + 3] = 255;
    }
  }
  return encodePng(size, rgba);
}

export function generateIcons() {
  mkdirSync(OUT, { recursive: true });
  const files = [
    ["icon-192.png", render(192)],
    ["icon-512.png", render(512)],
    ["icon-maskable-512.png", render(512, 0.78)],
    ["apple-touch-icon.png", render(180)],
  ];
  for (const [name, buf] of files) {
    writeFileSync(join(OUT, name), buf);
    console.log(`icons: ${name} ${buf.length} bytes`);
  }
}

// Also runnable directly: node scripts/generate-icons.mjs
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  generateIcons();
}
