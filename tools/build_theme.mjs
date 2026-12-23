/**
 * Build web/app.css from the hand-authored light stylesheet.
 *
 * Every literal colour in a colour-bearing declaration becomes
 * light-dark(<original>, <dark counterpart>).  The light value is kept
 * byte-for-byte, so the existing appearance does not change.  The dark
 * palette lives here so the many one-off editorial colours stay consistent
 * instead of drifting into a pile of selector overrides.
 *
 * Run: node tools/build_theme.mjs
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const sourcePath = path.join(root, "tools", "theme", "app.light.css");
const outputPath = path.join(root, "web", "app.css");

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const round = (v, digits = 3) => Number(v.toFixed(digits));
const hex2 = (v) => Math.round(clamp(v, 0, 1) * 255).toString(16).padStart(2, "0");

function parse(token) {
  const m = token.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (m) {
    let h = m[1].toLowerCase();
    if (h.length === 3) h = [...h].map((c) => c + c).join("");
    return {
      kind: "hex", hex: `#${h}`,
      r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16), a: 1,
    };
  }
  const r = token.match(/^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/i);
  if (!r) return null;
  return {
    kind: "rgba", r: Number(r[1]), g: Number(r[2]), b: Number(r[3]), a: r[4] === undefined ? 1 : Number(r[4]),
  };
}

function toHsl({ r, g, b }) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  const l = (max + min) / 2;
  if (max === min) return { h: 0, s: 0, l };
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h;
  if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return { h: h * 60, s, l };
}

function fromHsl(h, s, l) {
  h = ((h % 360) + 360) % 360;
  s = clamp(s, 0, 1); l = clamp(l, 0, 1);
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l - c / 2;
  let r = 0, g = 0, b = 0;
  if (h < 60) [r, g, b] = [c, x, 0];
  else if (h < 120) [r, g, b] = [x, c, 0];
  else if (h < 180) [r, g, b] = [0, c, x];
  else if (h < 240) [r, g, b] = [0, x, c];
  else if (h < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  return `#${hex2(r + m)}${hex2(g + m)}${hex2(b + m)}`;
}

/* ── Foreground: quiet ivory ink, bright mint accents, brass, coral ── */
function mapForeground(token) {
  const c = parse(token);
  if (!c || c.a < 1) return token;
  if (c.hex === "#3a2a12") return token; // dark text on the amber warning badge
  const { h, s, l } = toHsl(c);
  if (l >= 0.55) return token; // already light (on dark panels / coloured art)

  // Warm browns and antique golds become readable brass.
  if (h >= 20 && h <= 58 && s >= 0.15) {
    return fromHsl(h, clamp(Math.max(s * 0.95, 0.32), 0.32, 0.58), clamp(l + 0.39, 0.68, 0.79));
  }
  // Brick reds become a soft coral for errors and danger hints.
  if ((h < 22 || h > 335) && s >= 0.2) {
    return fromHsl(h, clamp(Math.max(s * 0.82, 0.38), 0.38, 0.58), clamp(l + 0.38, 0.70, 0.76));
  }
  // Saturated pine/teal inks are accents; lift them into mint.
  if (h >= 80 && h <= 200 && s >= 0.38 && l >= 0.2 && l <= 0.38) {
    return fromHsl(h, clamp(Math.max(s * 0.9, 0.38), 0.38, 0.52), clamp(l + 0.43, 0.70, 0.76));
  }
  // Neutral green-grey inks: map the old light-mode hierarchy onto ivory
  // with decreasing emphasis.  A little chroma keeps it from feeling grey.
  if (h >= 70 && h <= 220) {
    const light = l <= 0.18 ? 0.92 : l <= 0.23 ? 0.86 : l <= 0.28 ? 0.80 : l <= 0.34 ? 0.74 : l <= 0.40 ? 0.68 : 0.63;
    return fromHsl(h, Math.min(Math.max(s * 0.6, 0.06), 0.22), light);
  }
  return fromHsl(h, Math.min(s * 0.4, 0.1), l < 0.3 ? 0.86 : 0.72);
}

/* ── Borders: hairline ink-green, brass for warm notes, mint for accents ── */
const BORDER_KEEP = new Set(["#1c3044"]); // navy frame of the result illustration
function mapBorder(token) {
  const c = parse(token);
  if (!c) return token;
  if (c.kind === "rgba") {
    if (c.r === c.g && c.g === c.b) return token; // white hairlines on dark panels
    if (c.r === 203 && c.g === 218) return "rgba(132, 164, 148, .3)";
    if (c.r === 164 && c.g === 122) return "rgba(224, 181, 116, .65)";
    if (c.r === 47 && c.g === 118) return "rgba(116, 212, 180, .55)";
    return token;
  }
  if (BORDER_KEEP.has(c.hex)) return token;
  if (c.hex === "#84362b") return "#9d4438";
  const { h, s, l } = toHsl(c);
  if (l >= 0.62) {
    if (h >= 20 && h <= 60 && s >= 0.08) return fromHsl(h, clamp(s * 0.55, 0.18, 0.36), 0.32);
    if (h < 20 || h > 335) return fromHsl(h, clamp(s * 0.5, 0.22, 0.4), 0.36);
    return fromHsl(h, Math.min(s * 0.55, 0.22), 0.25);
  }
  if (l >= 0.38) {
    if (h >= 20 && h <= 60) return fromHsl(h, 0.45, 0.62);
    if (h < 20 || h > 335) return fromHsl(h, 0.45, 0.64);
    return fromHsl(h, clamp(s * 0.7, 0.2, 0.4), 0.52);
  }
  if (h >= 20 && h <= 60) return fromHsl(h, 0.48, 0.64);
  if (h < 20 || h > 335) return fromHsl(h, 0.5, 0.68);
  return fromHsl(h, clamp(Math.max(s * 0.9, 0.32), 0.32, 0.5), 0.62);
}

/* ── Surfaces ─────────────────────────────────────────────────────────── */
const BG_KEEP = new Set([
  // Palette swatches are samples of building palettes, not chrome.
  "#f2ead5", "#d4ad58", "#5b9bbd", "#f0eee1", "#329b84", "#78975a",
  "#c3bcab", "#4c5f72", "#c5a052", "#e9edf2", "#3c4b8b", "#8c6ac3",
  // Existing deep forest and navy art panels.
  "#101b2f", "#132339", "#173f35", "#1b4a3e", "#163a31", "#236454", "#e6b976",
]);
const BG_MAP = new Map(Object.entries({
  // Quiet green-black paper.
  "#ffffff": "#17221d", "#fff": "#17221d",
  "#fbfdfb": "#16211c", "#fcfdfb": "#16211c",
  "#f7faf7": "#17241e", "#f6faf7": "#17241e", "#f5faf6": "#17241e",
  "#f5f9f5": "#18251f", "#f4f8f4": "#18251f", "#f4f8f5": "#18251f",
  "#f3f8f4": "#18251f", "#f2f8f4": "#18251f", "#f3f9f5": "#18251f",
  "#f3f7f4": "#192620", "#f2f7f3": "#192620", "#f6f9f6": "#192620", "#f5f8f5": "#192620",
  "#edf6f1": "#1a2a23", "#edf4ee": "#1a2822", "#eef5ef": "#1a2722",
  "#eaf3ee": "#1b2b24", "#eef3ef": "#1a2722", "#f0f7f2": "#1b3028", "#eaf1eb": "#1a2722",
  // Warm paper slips for notes, stamps and warnings.
  "#f8f4eb": "#211e18", "#f6f4ef": "#1e1d19",
  "#fbf6ee": "#241f18", "#fdf8ef": "#241e16", "#faf6ee": "#221e18",
  "#fbf8f1": "#211e19", "#faf8f2": "#1e1d19", "#fdf8f1": "#221d17",
  "#fdf9f2": "#211d18", "#fbf9f3": "#1e1c18",
  "#fbf3ef": "#2a1b18", "#fffbfa": "#241a18",
  // Tracks, hatching and selection.
  "#dcebe1": "#1d2c25", "#a8cdbb": "#2f594b", "#cfe5d8": "#2a5143",
  "#d6e3da": "#22362e", "#e0ebe3": "#20332a",
  // Accent fills and status dots.
  "#246454": "#3fb296", "#5c9d8a": "#7bd4b8", "#2f7665": "#55c1a2",
  "#2e8c70": "#45c5a2", "#b65c49": "#e18675", "#b58a56": "#d8ab6d",
  "#b28655": "#d8ab6d", "#b18856": "#d8ab6d", "#b38751": "#d8ab6d", "#84362b": "#9f4135",
}));
function mapBackground(token) {
  const c = parse(token);
  if (!c) return token;
  if (c.kind === "rgba") {
    // Low-opacity whites already sit on deep forest panels: leave them be.
    if (c.r === 255 && c.g === 255 && c.b === 255) {
      if (c.a < 0.2) return token;
      return `rgba(255, 255, 255, ${round(clamp(c.a * 0.11, 0.035, 0.075))})`;
    }
    if (c.r === 178 && c.g === 134 && c.b === 85) return "rgba(111, 211, 178, .14)"; // underline behind the display accent
    if (c.r === 212 && c.g === 180 && c.b === 122 && c.a <= 0.18) return "rgba(212, 180, 122, .1)";
    return token;
  }
  if (BG_KEEP.has(c.hex)) return token;
  if (BG_MAP.has(c.hex)) return BG_MAP.get(c.hex);
  const { h, s, l } = toHsl(c);
  if (l >= 0.86) return h >= 20 && h <= 65 && s >= 0.15 ? "#201d18" : "#18241f";
  if (l >= 0.68) return h >= 20 && h <= 65 && s >= 0.15 ? "#2a2118" : "#1e2e27";
  if (l >= 0.38) return fromHsl(h, clamp(s, 0.25, 0.5), 0.62);
  return token;
}

function mapOutline(token) {
  const c = parse(token);
  if (!c) return token;
  if (c.kind === "rgba") {
    if (c.r === 47 && c.g === 118) return "rgba(116, 212, 180, .58)";
    if (c.r === 164 && c.g === 122) return "rgba(224, 181, 116, .42)";
    return token;
  }
  return c.hex === "#bfd1c5" ? "#3a5749" : token;
}

function mapShadow(token) {
  const c = parse(token);
  if (!c) return token;
  if (c.kind === "rgba") {
    if (c.r === 47 && c.g === 118) return `rgba(116, 212, 180, ${round(clamp(c.a * 1.7, 0.16, 0.3))})`;
    if (c.r === 46 && c.g === 140) return "rgba(69, 197, 162, .22)";
    if (c.r === 182 && c.g === 93) return "rgba(232, 140, 121, .22)";
    return token; // dark drop shadows and white inset highlights still read correctly
  }
  return mapBorder(token); // e.g. the selected-tab ring
}

const PROPERTY_MAPPER = (prop) => {
  if (prop === "color" || prop === "fill" || prop === "stroke" || prop === "caret-color" || prop === "text-decoration-color") return mapForeground;
  if (prop.startsWith("background")) return mapBackground;
  if (prop.startsWith("border")) return mapBorder;
  if (prop.startsWith("outline")) return mapOutline;
  if (prop === "scrollbar-color") return mapOutline;
  if (prop === "box-shadow" || prop === "text-shadow") return mapShadow;
  return null;
};

const COLOR_RE = /#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)/g;
let css = fs.readFileSync(sourcePath, "utf8");
let transformed = 0;
let skippedCustom = 0;

// Split into prelude/declaration segments.  Delimiters are kept verbatim so
// formatting and comments survive.  Only declaration values are rewritten.
css = css.replace(/([^{};]+)([{};])/g, (whole, segment, delimiter) => {
  if (delimiter === "{") return whole;
  const decl = segment.match(/^(\s*)([a-z-]+)(\s*:\s*)([\s\S]*)$/);
  if (!decl) return whole;
  const [, lead, prop, colon, value] = decl;
  if (prop.startsWith("--")) { skippedCustom++; return whole; }
  const mapper = PROPERTY_MAPPER(prop);
  if (!mapper) return whole;
  const next = value.replace(COLOR_RE, (token) => {
    const dark = mapper(token);
    if (dark === token) return token;
    transformed++;
    return `light-dark(${token}, ${dark})`;
  });
  return `${lead}${prop}${colon}${next}${delimiter}`;
});

const header = [
  "/* GENERATED from tools/theme/app.light.css by tools/build_theme.mjs.",
  "   Do not hand-edit this file: change the generator, then rebuild.",
  "   Colour tokens are light-dark(original, dark); theme.css selects the scheme. */",
  "",
].join("\n");
fs.writeFileSync(outputPath, header + css);
console.log(`Built ${path.relative(root, outputPath)}: ${transformed} colour tokens, ${skippedCustom} custom properties left for theme.css.`);
