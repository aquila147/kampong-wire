// One-off icon generator. No runtime dependencies: draws the Kampong Wire
// radio icon into an RGBA buffer and encodes it as PNG using Node's zlib.
// Run: node scripts/gen-icons.mjs   (then this file / scripts dir can stay out
// of the shipped app; it is not referenced by package.json).
import { deflateSync } from 'node:zlib';
import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const PUBLIC = join(dirname(fileURLToPath(import.meta.url)), '..', 'public');

// --- Design constants, expressed in a 512x512 reference space ---
const REF = 512;
const BG = [0x1a, 0x73, 0xe8]; // theme colour #1a73e8
const FG = [0xff, 0xff, 0xff]; // white
const CORNER = 96; // rounded-square radius
const SPEAKER = { cx: 176, cy: 256, r: 34 };
const ARCS = [
  { r: 88, w: 22 },
  { r: 148, w: 22 },
  { r: 208, w: 22 },
];
const ARC_CENTER = { x: 176, y: 256 }; // arcs radiate from the speaker
const ARC_HALF_ANGLE = Math.PI / 3; // open ~120deg wedge facing right

// Signed-distance helpers in reference space. Positive = inside.
function insideRoundedRect(x, y) {
  // distance to the rounded square covering the whole canvas
  const r = CORNER;
  const dx = Math.max(r - x, x - (REF - r), 0);
  const dy = Math.max(r - y, y - (REF - r), 0);
  return r - Math.hypot(dx, dy); // >0 inside
}
function insideCircle(x, y, c) {
  return c.r - Math.hypot(x - c.cx, y - c.cy);
}
function onArc(x, y, arc) {
  const dx = x - ARC_CENTER.x;
  const dy = y - ARC_CENTER.y;
  const dist = Math.hypot(dx, dy);
  const radial = arc.w / 2 - Math.abs(dist - arc.r); // within stroke band
  if (radial <= -1) return -1;
  // keep only the right-facing wedge so arcs look like radio waves
  const ang = Math.atan2(dy, dx); // -pi..pi, 0 points right
  const angDist = ARC_HALF_ANGLE - Math.abs(ang);
  return Math.min(radial, angDist * arc.r);
}

function colourAt(x, y) {
  // Returns [r,g,b,a] for a reference-space point (foreground over background
  // over transparent). Coverage is computed by the caller via supersampling.
  if (insideRoundedRect(x, y) < 0) return null; // transparent outside
  let fg = insideCircle(x, y, SPEAKER) >= 0;
  if (!fg) {
    for (const arc of ARCS) {
      if (onArc(x, y, arc) >= 0) {
        fg = true;
        break;
      }
    }
  }
  return fg ? FG : BG;
}

function render(size) {
  const ss = 4; // supersampling factor for anti-aliasing
  const scale = REF / size;
  const buf = Buffer.alloc(size * size * 4);
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      let r = 0, g = 0, b = 0, a = 0, n = ss * ss;
      for (let sy = 0; sy < ss; sy++) {
        for (let sx = 0; sx < ss; sx++) {
          const rx = (px + (sx + 0.5) / ss) * scale;
          const ry = (py + (sy + 0.5) / ss) * scale;
          const c = colourAt(rx, ry);
          if (c) {
            r += c[0];
            g += c[1];
            b += c[2];
            a += 255;
          }
        }
      }
      const i = (py * size + px) * 4;
      if (a === 0) {
        buf[i] = buf[i + 1] = buf[i + 2] = buf[i + 3] = 0;
      } else {
        // premultiply-free: average colour over covered samples, alpha over all
        const covered = a / 255;
        buf[i] = Math.round(r / covered);
        buf[i + 1] = Math.round(g / covered);
        buf[i + 2] = Math.round(b / covered);
        buf[i + 3] = Math.round(a / n);
      }
    }
  }
  return buf;
}

// --- Minimal PNG encoder (truecolour + alpha, 8-bit) ---
const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crc]);
}
function encodePng(rgba, size) {
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // colour type RGBA
  ihdr[10] = 0; // compression
  ihdr[11] = 0; // filter
  ihdr[12] = 0; // interlace
  // add a filter byte (0 = none) per scanline
  const stride = size * 4;
  const raw = Buffer.alloc((stride + 1) * size);
  for (let y = 0; y < size; y++) {
    raw[y * (stride + 1)] = 0;
    rgba.copy(raw, y * (stride + 1) + 1, y * stride, y * stride + stride);
  }
  const idat = deflateSync(raw, { level: 9 });
  return Buffer.concat([
    sig,
    chunk('IHDR', ihdr),
    chunk('IDAT', idat),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

for (const size of [192, 512]) {
  const png = encodePng(render(size), size);
  const out = join(PUBLIC, `icon-${size}.png`);
  writeFileSync(out, png);
  console.log(`wrote ${out} (${png.length} bytes)`);
}
