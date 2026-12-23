// TechText: the heading drawn as solid type, with a lens that follows the
// pointer over the first line and outlines the glyph under it, specks drifting
// off the selection box, spring-damped dragging, and a measurement frame around
// whatever is focused. At rest it is a plain, fully legible heading: the lens
// and the frame exist only while a pointer is over it, on devices that have one.
//
// This is a port of the ReactBits TechText component the old React app used
// (frontend/src/components/ui/TechText.jsx at d4171ac^), rewritten as plain
// canvas and DOM: no React, no motion library. The behaviour is the same; the
// colours come from the page tokens so it reads on paper, and the real heading
// text stays in the h1 for screen readers and copy-paste.
//
// createTechText(container, options) returns a destroy() that stops the frame
// loop and removes every listener and observer. The router calls it before the
// next view replaces this one, so route churn cannot leave a loop running.

const LABEL_FONT = "10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";
const FALLOFF_STEPS = 8;
const SPRING = 320;
const DAMPING = 22;
// Below this width the heading is small and touch is likely: dragging would
// fight vertical scrolling, so it is off.
const DRAG_MIN_WIDTH = 900;

const DEFAULTS = {
  text: "DermAssist", // a string, or an array of lines
  fontFamily: "",
  fontWeight: 600,
  fontSize: 150,
  letterSpacing: -0.05,
  color: "#111",
  accentColor: "#a33a2f",
  reach: 200,
  softness: 0.7,
  dashLength: 4,
  dashGap: 2,
  strokeWidth: 1.5,
  lineStyle: "dashed",
  reveal: "letter",
  specks: 15,
  selection: true,
  labels: true,
  draggable: true,
  speed: 1,
};

const approach = (current, target, dt, seconds) =>
  current + (target - current) * (1 - Math.exp(-dt / seconds));

function hexToRgb(hex) {
  let h = String(hex || "").replace("#", "");
  if (h.length === 3) h = h.replace(/./g, (c) => c + c);
  const n = parseInt(h.slice(0, 6), 16);
  return Number.isNaN(n) ? [17, 17, 17] : [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

const rgba = (hex, alpha) => {
  const [r, g, b] = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
};

function noise(...values) {
  let h = 2166136261;
  for (const value of values) {
    h = Math.imul(h ^ (value | 0), 16777619);
    h ^= h >>> 13;
    h = Math.imul(h, 0x5bd1e995);
    h ^= h >>> 15;
  }
  return (h >>> 0) / 4294967296;
}

const signed = (value) => (value > 0 ? `+${value}` : value < 0 ? `−${-value}` : "0");

export function createTechText(container, options = {}) {
  if (!container) return () => {};
  const canvas = document.createElement("canvas");
  canvas.className = "tech-text-canvas";
  canvas.setAttribute("aria-hidden", "true");
  container.appendChild(canvas);

  const ctx = canvas.getContext("2d");
  const scratch = document.createElement("canvas");
  const scratchCtx = scratch.getContext("2d");
  if (!ctx || !scratchCtx) {
    container.removeChild(canvas);
    return () => {};
  }

  const styles = getComputedStyle(container);
  const settings = {
    ...DEFAULTS,
    color: styles.getPropertyValue("--ink").trim() || DEFAULTS.color,
    accentColor: styles.getPropertyValue("--accent").trim() || DEFAULTS.accentColor,
    ...options,
  };

  const reducedMotion =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  // The lens is a pointer effect. On a device with no hover there is nothing to
  // follow, and running it would only cover letters, so it never starts there.
  const canHover =
    typeof window.matchMedia !== "function" || !window.matchMedia("(hover: none)").matches;

  let width = 1;
  let height = 1;
  let dpr = 1;
  let raf = 0;
  let last = performance.now();
  let visible = true;
  let alive = true;
  let layoutKey = "";
  let requestedFont = "";
  let word = null;
  let glyphs = [];
  let presence = 0;
  let clock = 0;
  let pulse = 0;
  let placed = false;
  let dragging = -1;
  const pointer = { x: 0, y: 0, inside: false };
  const grab = { x: 0, y: 0 };
  const lens = { x: 0, y: 0 };
  const frame = { x1: 0, y1: 0, x2: 0, y2: 0, alpha: 0, index: -1 };

  const family = (s) => s.fontFamily || getComputedStyle(container).fontFamily || "sans-serif";
  const fontFor = (s, size) => `${s.fontWeight} ${size}px ${family(s)}`;

  const setFont = (target, s, size) => {
    target.font = fontFor(s, size);
    if ("letterSpacing" in target) target.letterSpacing = `${s.letterSpacing * size}px`;
    target.textAlign = "left";
    target.textBaseline = "alphabetic";
  };

  const refreshFonts = () => {
    layoutKey = "";
    if (!alive) return;
    if (reducedMotion) drawStatic();
    else wake();
  };

  function sprite(s, view, glyph, stroke, baseline) {
    const pad = Math.ceil(s.strokeWidth * 2 + 4);
    const left = glyph.box.x1 - pad;
    const top = glyph.box.y1 - pad;
    const w = glyph.box.x2 - glyph.box.x1 + pad * 2;
    const h = glyph.box.y2 - glyph.box.y1 + pad * 2;
    const image = document.createElement("canvas");
    image.width = Math.max(1, Math.ceil(w * dpr));
    image.height = Math.max(1, Math.ceil(h * dpr));
    const c = image.getContext("2d");
    if (!c) return { image, left, top };
    c.setTransform(dpr, 0, 0, dpr, -left * dpr, -top * dpr);
    setFont(c, s, view.size);
    if (stroke) {
      c.lineJoin = "round";
      c.lineWidth = s.strokeWidth * 2;
      c.lineCap = "butt";
      c.strokeStyle = s.color;
      if (s.lineStyle !== "solid") {
        c.setLineDash([Math.max(1, s.dashLength), Math.max(1, s.dashGap)]);
      }
      c.strokeText(glyph.char, glyph.x, baseline);
      c.setLineDash([]);
      c.globalCompositeOperation = "destination-out";
      c.fillStyle = "#000000";
      c.fillText(glyph.char, glyph.x, baseline);
      c.globalCompositeOperation = "source-over";
    } else {
      c.fillStyle = s.color;
      c.fillText(glyph.char, glyph.x, baseline);
    }
    return { image, left, top };
  }

  const linesOf = (s) => (Array.isArray(s.text) ? s.text : [s.text]);

  function ensureLayout(s) {
    const lines = linesOf(s);
    const key = [
      lines.join("\u0000"), family(s), s.fontWeight, s.fontSize, s.letterSpacing, s.color,
      s.dashLength, s.dashGap, s.strokeWidth, s.lineStyle, width, height, dpr,
    ].join("|");
    if (key === layoutKey && word) return word;
    layoutKey = key;

    const wanted = fontFor(s, 64);
    if (document.fonts && wanted !== requestedFont) {
      requestedFont = wanted;
      document.fonts.load(wanted, lines.join(" ")).then(refreshFonts, refreshFonts);
    }

    const probe = scratchCtx;
    setFont(probe, s, s.fontSize);
    let widest = 1;
    let stacked = 0;
    let lead = 0;
    for (const line of lines) {
      const m = probe.measureText(line);
      widest = Math.max(widest, m.actualBoundingBoxLeft + m.actualBoundingBoxRight);
      const ink = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
      stacked += ink;
      lead = Math.max(lead, ink);
    }
    const gap = lead * 0.18;
    const totalInk = stacked + gap * (lines.length - 1);
    const fit = Math.min(1, (width * 0.9) / widest, (height * 0.78) / Math.max(totalInk, 1));
    const size = s.fontSize * fit;
    setFont(probe, s, size);

    // Place the block of lines as a whole, then each line inside it.
    const metrics = lines.map((line) => probe.measureText(line));
    let blockHeight = 0;
    metrics.forEach((m, i) => {
      blockHeight += m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
      if (i > 0) blockHeight += size * 0.18;
    });
    let cursor = (height - blockHeight) / 2;

    const next = {
      size, top: Infinity, bottom: -Infinity, left: Infinity, right: -Infinity,
      firstLine: null, lines: [], band: null,
    };
    const placed = [];
    lines.forEach((line, lineIndex) => {
      const m = metrics[lineIndex];
      const inkWidth = m.actualBoundingBoxLeft + m.actualBoundingBoxRight;
      const inkHeight = m.actualBoundingBoxAscent + m.actualBoundingBoxDescent;
      const x = (width - inkWidth) / 2 + m.actualBoundingBoxLeft;
      const baseline = cursor + m.actualBoundingBoxAscent;
      next.top = Math.min(next.top, baseline - m.actualBoundingBoxAscent);
      next.bottom = Math.max(next.bottom, baseline + m.actualBoundingBoxDescent);
      next.left = Math.min(next.left, x - m.actualBoundingBoxLeft);
      next.right = Math.max(next.right, x + m.actualBoundingBoxRight);
      next.lines.push({
        top: baseline - m.actualBoundingBoxAscent,
        bottom: baseline + m.actualBoundingBoxDescent,
      });
      if (lineIndex === 0) {
        // The lens lives on the first line only: it measures the headline, and
        // the second line stays clean so the heading is always readable.
        next.firstLine = next.lines[0];
      }
      placed.push({ line, x, baseline });
      cursor += inkHeight + size * 0.18;
    });
    // Everything the lens draws is clipped to this band. It stops one pixel
    // above the second line's ink, so the second line never sees the lens.
    next.band = {
      top: Math.max(0, next.lines[0].top - 48),
      bottom: next.lines.length > 1 ? next.lines[1].top - 1 : next.lines[0].bottom + 48,
    };
    word = next;

    const previous = glyphs;
    glyphs = [];
    placed.forEach(({ line, x, baseline }, lineIndex) => {
      let prefix = "";
      Array.from(line).forEach((char, i) => {
        prefix += char;
        const own = probe.measureText(char);
        const gx = x + probe.measureText(prefix).width - own.width;
        if (!char.trim()) return;
        const base = {
          char,
          line: lineIndex,
          x: gx,
          box: {
            x1: gx - own.actualBoundingBoxLeft,
            y1: baseline - own.actualBoundingBoxAscent,
            x2: gx + own.actualBoundingBoxRight,
            y2: baseline + own.actualBoundingBoxDescent,
          },
        };
        const kept = previous[glyphs.length];
        glyphs.push({
          ...base,
          offset: kept && kept.char === char ? kept.offset : { x: 0, y: 0 },
          velocity: { x: 0, y: 0 },
          outline: 0,
          index: i,
          fill: sprite(s, next, base, false, baseline),
          dashes: sprite(s, next, base, true, baseline),
        });
      });
    });
    dragging = -1;
    frame.index = -1;
    return next;
  }

  function glyphAt(x, y) {
    const line = word && word.firstLine;
    if (!line || y < line.top - 24 || y > line.bottom + 24) return -1;
    let best = -1;
    let bestDistance = Infinity;
    glyphs.forEach((glyph, i) => {
      if (glyph.line !== 0) return;
      const x1 = glyph.box.x1 + glyph.offset.x;
      const x2 = glyph.box.x2 + glyph.offset.x;
      const d = x < x1 ? x1 - x : x > x2 ? x - x2 : 0;
      if (d < bestDistance) {
        bestDistance = d;
        best = i;
      }
    });
    return bestDistance < 28 ? best : -1;
  }

  function falloff(target, cx, cy, radius, strength, softness) {
    const inner = Math.min(1, Math.max(0, 1 - softness));
    const gradient = target.createRadialGradient(cx, cy, 0, cx, cy, radius);
    gradient.addColorStop(0, `rgba(0, 0, 0, ${strength})`);
    if (inner > 0.995) {
      gradient.addColorStop(0.995, `rgba(0, 0, 0, ${strength})`);
      gradient.addColorStop(1, "rgba(0, 0, 0, 0)");
      return gradient;
    }
    for (let i = 0; i <= FALLOFF_STEPS; i += 1) {
      const t = i / FALLOFF_STEPS;
      const eased = t * t * (3 - 2 * t);
      gradient.addColorStop(inner + (1 - inner) * t, `rgba(0, 0, 0, ${strength * (1 - eased)})`);
    }
    return gradient;
  }

  function blit(target, art, dx, dy, originX, originY) {
    target.drawImage(
      art.image,
      Math.round((art.left + dx) * dpr - originX),
      Math.round((art.top + dy) * dpr - originY)
    );
  }

  function drawReveal(s) {
    const radius = s.reach * dpr;
    const cx = lens.x * dpr;
    const cy = lens.y * dpr;
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = falloff(ctx, cx, cy, radius, presence, s.softness);
    ctx.fillRect(cx - radius, cy - radius, radius * 2, radius * 2);
    ctx.globalCompositeOperation = "source-over";

    const x0 = Math.max(0, Math.floor(cx - radius));
    const y0 = Math.max(0, Math.floor(cy - radius));
    const x1 = Math.min(canvas.width, Math.ceil(cx + radius));
    const y1 = Math.min(canvas.height, Math.ceil(cy + radius));
    if (x1 <= x0 || y1 <= y0) return;
    const w = x1 - x0;
    const h = y1 - y0;
    if (scratch.width < w || scratch.height < h) {
      scratch.width = Math.max(scratch.width, w);
      scratch.height = Math.max(scratch.height, h);
    }
    scratchCtx.setTransform(1, 0, 0, 1, 0, 0);
    scratchCtx.globalCompositeOperation = "source-over";
    scratchCtx.clearRect(0, 0, w, h);
    for (const glyph of glyphs) {
      blit(scratchCtx, glyph.dashes, glyph.offset.x, glyph.offset.y, x0, y0);
    }
    scratchCtx.globalCompositeOperation = "destination-in";
    scratchCtx.fillStyle = falloff(scratchCtx, cx - x0, cy - y0, radius, 1, s.softness);
    scratchCtx.fillRect(0, 0, w, h);
    scratchCtx.globalCompositeOperation = "source-over";
    ctx.globalAlpha = presence;
    ctx.drawImage(scratch, 0, 0, w, h, x0, y0, w, h);
    ctx.globalAlpha = 1;
  }

  const crisp = (value) => (Math.round(value * dpr) + 0.5) / dpr;

  function perimeterPoint(distance, w, h) {
    let d = ((distance % (2 * (w + h))) + 2 * (w + h)) % (2 * (w + h));
    if (d < w) return [frame.x1 + d, frame.y1, 0, -1];
    d -= w;
    if (d < h) return [frame.x2, frame.y1 + d, 1, 0];
    d -= h;
    if (d < w) return [frame.x2 - d, frame.y2, 0, 1];
    d -= w;
    return [frame.x1, frame.y2 - d, -1, 0];
  }

  function drawSpecks(s, a) {
    const w = frame.x2 - frame.x1;
    const h = frame.y2 - frame.y1;
    if (w < 2 || h < 2) return;
    const perimeter = 2 * (w + h);
    const seed = frame.index + 1;
    const grid = 3;

    for (let k = 0; k < s.specks; k += 1) {
      const period = 0.5 + noise(seed, k, 11) * 1.2;
      const t = pulse / period + noise(seed, k, 17);
      const cycle = Math.floor(t);
      const life = t - cycle;
      if (life > 0.7) continue;
      const [px, py, nx, ny] = perimeterPoint(noise(seed, k, cycle) * perimeter, w, h);
      const pick = noise(seed, k, cycle, 2);
      const size = pick < 0.46 ? 2 : pick < 0.7 ? 3 : pick < 0.84 ? 5 : pick < 0.94 ? 8 : 11;
      const large = size >= 8;
      const out = (large ? 9 : 4) + Math.floor(noise(seed, k, cycle, 1) * 5) * grid;
      const x = frame.x1 + Math.round((px + nx * out - frame.x1) / grid) * grid;
      const y = frame.y1 + Math.round((py + ny * out - frame.y1) / grid) * grid;
      const tone = noise(seed, k, cycle, 3);
      const blink = life < 0.06 || (life > 0.32 && life < 0.36) ? 0.35 : 1;
      const alpha = a * (large ? 0.3 + 0.4 * tone : 0.3 + 0.6 * tone) * blink;
      const left = Math.round(x - size / 2);
      const top = Math.round(y - size / 2);
      if (tone < 0.26 || (large && tone < 0.78)) {
        ctx.strokeStyle = rgba(s.accentColor, alpha);
        ctx.strokeRect(left + 0.5, top + 0.5, size, size);
        if (large && tone > 0.5) {
          ctx.fillStyle = rgba(s.accentColor, alpha);
          ctx.fillRect(Math.round(x) - 1, Math.round(y) - 1, 2, 2);
        }
      } else {
        ctx.fillStyle = rgba(s.accentColor, alpha);
        ctx.fillRect(left, top, size, size);
      }
    }

    for (let j = 0; j < 2; j += 1) {
      const head = (pulse * 0.42 * s.speed + j * 0.5) * perimeter;
      for (let i = 0; i < 4; i += 1) {
        const [x, y] = perimeterPoint(head - i * 6, w, h);
        const size = i === 0 ? 3 : 2;
        ctx.fillStyle = rgba(s.accentColor, a * [0.95, 0.55, 0.32, 0.16][i]);
        ctx.fillRect(Math.round(x - size / 2), Math.round(y - size / 2), size, size);
      }
    }
  }

  function drawFrame(s) {
    const glyph = glyphs[frame.index];
    if (!glyph || frame.alpha < 0.01) return;
    const a = frame.alpha;
    const x1 = crisp(frame.x1);
    const y1 = crisp(frame.y1);
    const x2 = crisp(frame.x2);
    const y2 = crisp(frame.y2);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const moved = Math.hypot(glyph.offset.x, glyph.offset.y);
    if (moved > 1) {
      const hx = (glyph.box.x1 + glyph.box.x2) / 2;
      const hy = (glyph.box.y1 + glyph.box.y2) / 2;
      ctx.beginPath();
      ctx.moveTo(hx, hy);
      ctx.lineTo(hx + glyph.offset.x, hy + glyph.offset.y);
      ctx.setLineDash([3, 4]);
      ctx.lineWidth = 1;
      ctx.strokeStyle = rgba(s.accentColor, 0.45 * a);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.rect(Math.round(hx) - 2, Math.round(hy) - 2, 4, 4);
      ctx.fillStyle = rgba(s.accentColor, 0.7 * a);
      ctx.fill();
    }

    ctx.beginPath();
    ctx.rect(x1, y1, x2 - x1, y2 - y1);
    ctx.lineWidth = 1;
    ctx.strokeStyle = rgba(s.accentColor, 0.5 * a);
    ctx.stroke();

    ctx.beginPath();
    for (const [cx, cy] of [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]) {
      ctx.rect(Math.round(cx) - 2, Math.round(cy) - 2, 5, 5);
    }
    ctx.fillStyle = rgba(s.accentColor, 0.95 * a);
    ctx.fill();

    if (s.specks > 0) {
      ctx.lineWidth = 1;
      drawSpecks(s, a);
    }

    if (!s.labels) return;
    ctx.font = LABEL_FONT;
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.fillStyle = rgba(s.accentColor, 0.62 * a);
    const label =
      moved > 1
        ? `${signed(Math.round(glyph.offset.x))}, ${signed(Math.round(-glyph.offset.y))}`
        : `${glyph.char}  ${Math.round(glyph.box.x2 - glyph.box.x1)} × ${Math.round(
            glyph.box.y2 - glyph.box.y1
          )}`;
    ctx.fillText(label, Math.round(frame.x1), Math.round(frame.y1) - 7);
  }

  // One frame, no loop: what reduced motion gets.
  function drawStatic() {
    const s = settings;
    ensureLayout(s);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = "source-over";
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.globalAlpha = 1;
    for (const glyph of glyphs) blit(ctx, glyph.fill, 0, 0, 0, 0);
    ctx.globalAlpha = 1;
  }

  function tick(now) {
    raf = 0;
    if (!alive) return;
    const s = settings;
    const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
    last = now;
    const view = ensureLayout(s);

    pulse += dt;
    let targetX = pointer.x;
    let targetY = pointer.y;
    if (view.firstLine) {
      // Clamped to the first line: the lens never reaches the second line.
      targetY = Math.min(Math.max(targetY, view.firstLine.top), view.firstLine.bottom);
    }
    const active = pointer.inside || dragging >= 0;
    if (active && !placed) {
      lens.x = targetX;
      lens.y = targetY;
    }
    if (active) {
      const lag = pointer.inside ? 0.05 : 0.22;
      lens.x = approach(lens.x, targetX, dt, lag);
      lens.y = approach(lens.y, targetY, dt, lag);
    }
    placed = active;
    presence = approach(presence, s.reveal === "area" && active && dragging < 0 ? 1 : 0, dt, 0.16);

    let moving = false;
    glyphs.forEach((glyph, i) => {
      if (i === dragging) {
        glyph.offset.x = approach(glyph.offset.x, pointer.x - grab.x, dt, 0.03);
        glyph.offset.y = approach(glyph.offset.y, pointer.y - grab.y, dt, 0.03);
        glyph.velocity.x = 0;
        glyph.velocity.y = 0;
        moving = true;
        return;
      }
      const { offset, velocity } = glyph;
      if (
        Math.abs(offset.x) < 0.05 &&
        Math.abs(offset.y) < 0.05 &&
        Math.hypot(velocity.x, velocity.y) < 0.5
      ) {
        offset.x = 0;
        offset.y = 0;
        velocity.x = 0;
        velocity.y = 0;
        return;
      }
      velocity.x += (-SPRING * offset.x - DAMPING * velocity.x) * dt;
      velocity.y += (-SPRING * offset.y - DAMPING * velocity.y) * dt;
      offset.x += velocity.x * dt;
      offset.y += velocity.y * dt;
      moving = true;
    });

    const focus = dragging >= 0 ? dragging : active ? glyphAt(lens.x, lens.y) : -1;
    if (focus >= 0 && s.selection) {
      const glyph = glyphs[focus];
      const bx1 = glyph.box.x1 + glyph.offset.x - 6;
      const by1 = glyph.box.y1 + glyph.offset.y - 6;
      const bx2 = glyph.box.x2 + glyph.offset.x + 6;
      const by2 = glyph.box.y2 + glyph.offset.y + 6;
      if (frame.index < 0 || frame.alpha < 0.02) {
        frame.x1 = bx1;
        frame.y1 = by1;
        frame.x2 = bx2;
        frame.y2 = by2;
      }
      const glide = focus === dragging ? 0.02 : 0.08;
      frame.x1 = approach(frame.x1, bx1, dt, glide);
      frame.y1 = approach(frame.y1, by1, dt, glide);
      frame.x2 = approach(frame.x2, bx2, dt, glide);
      frame.y2 = approach(frame.y2, by2, dt, glide);
      frame.index = focus;
    }
    frame.alpha = approach(frame.alpha, focus >= 0 && s.selection ? 1 : 0, dt, 0.1);

    glyphs.forEach((glyph, i) => {
      const target = s.reveal === "letter" && i === focus && i !== dragging ? 1 : 0;
      glyph.outline = approach(glyph.outline, target, dt, 0.09);
      if (Math.abs(glyph.outline - target) > 0.002) moving = true;
      else glyph.outline = target;
    });

    if (canDrag(s)) {
      container.style.cursor = dragging >= 0 ? "grabbing" : focus >= 0 && pointer.inside ? "grab" : "";
    }

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = "source-over";
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const glyph of glyphs) {
      const moved = Math.hypot(glyph.offset.x, glyph.offset.y);
      if (moved > 1) {
        ctx.globalAlpha = Math.min(1, moved / 24) * 0.55;
        blit(ctx, glyph.dashes, 0, 0, 0, 0);
        ctx.globalAlpha = 1;
      }
    }
    for (const glyph of glyphs) {
      if (glyph.outline < 0.999) {
        ctx.globalAlpha = 1 - glyph.outline;
        blit(ctx, glyph.fill, glyph.offset.x, glyph.offset.y, 0, 0);
      }
      if (glyph.outline > 0.001) {
        ctx.globalAlpha = glyph.outline;
        blit(ctx, glyph.dashes, glyph.offset.x, glyph.offset.y, 0, 0);
      }
      ctx.globalAlpha = 1;
    }
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.beginPath();
    ctx.rect(0, Math.round(view.band.top * dpr), canvas.width, Math.round((view.band.bottom - view.band.top) * dpr));
    ctx.clip();
    if (presence > 0.001) drawReveal(s);
    drawFrame(s);
    ctx.restore();

    if (pointer.inside && visible && alive) raf = requestAnimationFrame(tick);
    else raf = 0;
  }

  function wake() {
    if (reducedMotion || !canHover || raf || !visible || !alive) return;
    last = performance.now();
    raf = requestAnimationFrame(tick);
  }

  function resize() {
    if (!alive) return;
    width = Math.max(1, container.clientWidth);
    height = Math.max(1, container.clientHeight);
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    layoutKey = "";
    // First paint: a complete frame straight away, then animate over it. The
    // heading is never an empty box on a slow connection.
    drawStatic();
    if (!reducedMotion && canHover && pointer.inside) wake();
  }

  const canDrag = (s) =>
    Boolean(s.draggable) && window.innerWidth >= DRAG_MIN_WIDTH && !window.matchMedia("(pointer: coarse)").matches;

  const locate = (e) => {
    const rect = container.getBoundingClientRect();
    pointer.x = e.clientX - rect.left;
    pointer.y = e.clientY - rect.top;
  };
  const onMove = (e) => {
    locate(e);
    pointer.inside = true;
    wake();
  };
  // Back to rest: no lens, no measurement frame over the letters, nothing left
  // running. This is the state the heading sits in when nobody is pointing at it.
  function restoreRest() {
    pointer.inside = false;
    dragging = -1;
    cancelAnimationFrame(raf);
    raf = 0;
    presence = 0;
    frame.alpha = 0;
    frame.index = -1;
    glyphs.forEach((glyph) => {
      glyph.outline = 0;
      glyph.offset.x = 0;
      glyph.offset.y = 0;
      glyph.velocity.x = 0;
      glyph.velocity.y = 0;
    });
    container.style.cursor = "";
    drawStatic();
  }

  const onLeave = () => {
    if (dragging >= 0) return;
    restoreRest();
  };
  const onDown = (e) => {
    locate(e);
    pointer.inside = true;
    if (canDrag(settings) && (e.pointerType !== "mouse" || e.button === 0)) {
      const index = glyphAt(pointer.x, pointer.y);
      if (index >= 0) {
        dragging = index;
        grab.x = pointer.x - glyphs[index].offset.x;
        grab.y = pointer.y - glyphs[index].offset.y;
        container.setPointerCapture?.(e.pointerId);
      }
    }
    wake();
  };
  const onUp = (e) => {
    if (dragging >= 0) {
      dragging = -1;
      container.releasePointerCapture?.(e.pointerId);
      const rect = container.getBoundingClientRect();
      pointer.inside =
        e.clientX >= rect.left &&
        e.clientX <= rect.right &&
        e.clientY >= rect.top &&
        e.clientY <= rect.bottom;
    }
    wake();
  };

  const interactive = canHover && !reducedMotion;
  if (interactive) {
    container.addEventListener("pointermove", onMove, { passive: true });
    container.addEventListener("pointerenter", onMove, { passive: true });
    container.addEventListener("pointerdown", onDown, { passive: true });
    container.addEventListener("pointerup", onUp, { passive: true });
    container.addEventListener("pointercancel", onUp, { passive: true });
    container.addEventListener("pointerleave", onLeave, { passive: true });
  }

  const resizeObserver = new ResizeObserver(resize);
  resizeObserver.observe(container);
  let intersectionObserver = null;
  if (!reducedMotion && typeof IntersectionObserver === "function") {
    intersectionObserver = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      wake();
    });
    intersectionObserver.observe(container);
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(refreshFonts, refreshFonts);

  resize();
  if (reducedMotion) drawStatic();

  return function destroy() {
    alive = false;
    cancelAnimationFrame(raf);
    raf = 0;
    resizeObserver.disconnect();
    if (intersectionObserver) intersectionObserver.disconnect();
    if (interactive) {
      container.removeEventListener("pointermove", onMove);
      container.removeEventListener("pointerenter", onMove);
      container.removeEventListener("pointerdown", onDown);
      container.removeEventListener("pointerup", onUp);
      container.removeEventListener("pointercancel", onUp);
      container.removeEventListener("pointerleave", onLeave);
    }
    if (canvas.parentNode === container) container.removeChild(canvas);
  };
}
