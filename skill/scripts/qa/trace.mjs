#!/usr/bin/env node
// The motion trace (house taste MO-6): every animated object's world transform, sampled through the film's own seek.
//
// Usage: node trace.mjs --film <film dir> --out <trace.json> [--fps 30] [--duration <s>] [--find-scene] [--names <json>]
//
// Serves the film folder, read-only, on the loopback address 127.0.0.1, opens it in headless Chrome (CHROME_BIN, else the usual install
// paths) over the DevTools protocol, waits for window.__film.ready, then for every 1/fps of the timeline calls
// window.__film.render(t) (the deterministic seek HyperFrames renders with) and records, for each Object3D whose local
// transform or visibility changes anywhere in the film, its world position, world quaternion, world scale, its
// projected screen position in pixels and whether it is visible; the camera's world position and quaternion; and each
// `.lbl` element's centre (px), rotation and opacity. WebGL drawing is skipped (renderer.render only updates the
// matrices after the film's first draw), so tracing costs almost no GPU time. The film must expose window.__pvScene and window.__pvCamera (the starter
// does); a film without them fails. --find-scene instead takes the scene and camera passed to renderer.render, for
// films made before the globals existed (calibration only). Duration: --duration, else DUR from timing.json or src/timing.js.
// --names: the brand pack's compat.names, {current name: earlier name} for the page globals (__pvScene, __pvCamera,
// __pvKit) and the stage kit's userData marks (pv, pvTouch, pvFrame, pvFace, pvBackdrop). Each name is read on its own,
// the current one first, so a film built on an earlier kit, or one with a refreshed kit whose film.js still uses the
// older globals, gets traced in just the same way.
// Writes {fps, width, height, times, objects: [{name, type, static, ancestors, drawn, data}], camera, labels} with data as base64 float32 rows,
// and `stage`: {kit: the film's stage kit version or null, touches: [each second a visible prop placed by touchProp was nearest its touch place], phone_screens: [{name, open: [uOpen per sample],
// longest_still_s}], floors: [{name, backdrop, true_depth_frac, true_depth_spans, scenery}], frames: [{name, item, border,
// size: the item's face [w, h], data: per sample the overlay's rectangle [u0, v0, u1, v1] in the item's face (0 to 1) and
// its shown opacity}], props: [{name, over, bleed, inside: the named objects it sits in, data: per sample the pixel box
// [x0, y0, x1, y1, shown] of an object the stage kit's markProp named}]}, the stage kit's marks that
// scripts/qa/stage_checks.py, timing_checks.py and prop_layout.py gate (PS-3, MO-7, CO-10, CO-7,
// and a pack's inner-fill rule on an overlay frameInItem placed).
// Node 22+ (global WebSocket, fetch); no npm packages.
/* global WebSocket, fetch, setTimeout, process, console */
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { closeSync, constants, existsSync, fstatSync, mkdtempSync, openSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, normalize, resolve, sep } from "node:path";

// the base's own variables, as scripts/skill_env.py lists them: an unknown one, or PROMOSKILL_HEADLESS set to anything
// but 1, is refused before anything else runs
const KNOWN_ENV = ["HEADLESS", "VENV_DIR", "VERSION", "TRACE_NO_SANDBOX", "TEST_PYTHON", "TEST_SITE", "TEST_NO_VMAF", "TEST_HEARD"]
  .map((n) => `PROMOSKILL_${n}`);
const unknownEnv = Object.keys(process.env).filter((k) => k.startsWith("PROMOSKILL_") && !KNOWN_ENV.includes(k)).sort();
if (unknownEnv.length) {
  console.error(`trace.mjs: unknown PROMOSKILL_* variable(s) ${unknownEnv.join(", ")}: that prefix is the skill's own`);
  process.exit(2);
}
if (process.env.PROMOSKILL_HEADLESS !== undefined && process.env.PROMOSKILL_HEADLESS !== "1") {
  console.error("trace.mjs: PROMOSKILL_HEADLESS must be 1 or unset");
  process.exit(2);
}

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith("--")) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith("--") ? all[i + 1] : true]);
  return acc;
}, []));
if (!args.film || !args.out) {
  console.error("usage: node trace.mjs --film <film dir> --out <trace.json> [--fps 30] [--duration <s>] [--find-scene] [--names <json>]");
  process.exit(2);
}
// the names --names may map, as scripts/packs.py COMPAT_NAMES lists them, each to an earlier name that is no name an
// object already carries (Object.prototype's own names, as scripts/packs.py OBJECT_NAMES lists them)
const COMPAT_NAMES = ["__pvScene", "__pvCamera", "__pvKit", "pv", "pvTouch", "pvFrame", "pvFace", "pvBackdrop"];
const NAME = /^[A-Za-z_$][A-Za-z0-9_$]{0,39}$/;
const RESERVED_NAMES = new Set(["constructor", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
  "__lookupSetter__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toString", "toLocaleString", "valueOf"]);
let NAMES = {};
if (args.names !== undefined) {
  try {
    NAMES = JSON.parse(String(args.names));
  } catch {
    NAMES = null;
  }
  if (!NAMES || typeof NAMES !== "object" || Array.isArray(NAMES) || !Object.entries(NAMES).every(([k, v]) => COMPAT_NAMES.includes(k) && typeof v === "string" && NAME.test(v)
      && !RESERVED_NAMES.has(v) && !COMPAT_NAMES.includes(v))) {
    console.error("--names must be JSON: an object of {current name: earlier name}");
    process.exit(2);
  }
}
const FILM = resolve(args.film);
const FPS = Number(args.fps || 30);
let DUR = args.duration ? Number(args.duration) : null;
function timing() {
  if (existsSync(join(FILM, "timing.json"))) return JSON.parse(readFileSync(join(FILM, "timing.json"), "utf8"));
  if (existsSync(join(FILM, "src", "timing.js"))) {
    const t = readFileSync(join(FILM, "src", "timing.js"), "utf8");
    return JSON.parse(t.slice(t.indexOf("{"), t.lastIndexOf("}") + 1));
  }
  return {};
}
const TIMING = timing();
if (DUR === null) DUR = TIMING.DUR || null;
if (!DUR) {
  console.error("no duration: pass --duration or give the film a timing.json");
  process.exit(2);
}

export function chromePath() {
  const c = [process.env.CHROME_BIN, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
  return c.find((p) => p && existsSync(p)) || null;
}

const html = readFileSync(join(FILM, "index.html"), "utf8");
const size = /data-width="(\d+)" data-height="(\d+)"/.exec(html);
const W = size ? Number(size[1]) : 1920;
const H = size ? Number(size[2]) : 1080;
// --find-scene: renderer.render records the scene and camera it is given (the biggest scene wins: effect passes render
// their own one-quad scenes). In every trace, drawing is skipped and only the matrices are updated.
// WebGLRenderer.render is an instance method, so the hook takes the renderer from the first scene it draws (through
// Scene.onBeforeRender, which renderer.render calls) and replaces that instance's render with one that only updates the
// matrices and records the scene and camera: after the film's first draw, nothing is drawn.
const HOOK = `<script type="module">
import * as T from "three";
const seen = new Map(), drawn = new Set();
const note = (scene, camera) => { let n = 0; scene.traverse(() => n++); seen.set(scene, { camera, n }); drawn.add(scene); };
const base = T.Scene.prototype.onBeforeRender;
T.Scene.prototype.onBeforeRender = function (renderer, scene, camera) {
  note(scene, camera);
  if (!renderer.__pvNoDraw) {
    renderer.__pvNoDraw = true;
    renderer.render = function (s, c) {
      if (s && s.isScene) { if (s.matrixWorldAutoUpdate !== false) s.updateMatrixWorld(); note(s, c); }
      if (c && c.parent === null && c.matrixWorldAutoUpdate !== false) c.updateMatrixWorld();
    };
  }
  return base.apply(this, arguments);
};
window.__pvTraceSeen = seen;
window.__traceDrawn = drawn;
</script>`;
const page = html.replace(/<script type="module" src="src\/film\.js"><\/script>/, `${HOOK}\n<script type="module" src="src/film.js"></script>`)
  .replace(/<audio [^>]*>(<\/audio>)?/g, "");

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json", ".png": "image/png",
  ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".woff": "font/woff",
  ".ttf": "font/ttf", ".otf": "font/otf", ".mp4": "video/mp4", ".webm": "video/webm", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".css": "text/css" };
// Only the film's own files: no dotfile or dot-folder anywhere in the path (a film's .env, .git, .hyperframes), and the
// real path (links resolved) must stay inside the film's real folder.
const FILM_REAL = realpathSync(FILM);
const server = createServer((req, res) => {
  let url;
  try {
    url = decodeURIComponent((req.url || "/").split("?")[0]);
  } catch {
    res.writeHead(400).end();
    return;
  }
  if (req.method !== "GET") { res.writeHead(405).end(); return; }
  if (url === "/" || url === "/index.html") { res.writeHead(200, { "content-type": "text/html" }).end(page); return; }
  if (url.split("/").some((part) => part.startsWith("."))) { res.writeHead(404).end(); return; }
  const p = normalize(join(FILM, url));
  if (!(p + sep).startsWith(FILM + sep) || !existsSync(p)) { res.writeHead(404).end(); return; }
  const real = realpathSync(p);
  if (!(real + sep).startsWith(FILM_REAL + sep)) { res.writeHead(404).end(); return; }
  // serve the file opened here, and only if it is still the one checked: a path swapped after the check is refused
  let fd;
  try { fd = openSync(real, constants.O_RDONLY | constants.O_NOFOLLOW); } catch { res.writeHead(404).end(); return; }
  try {
    const st = fstatSync(fd), again = statSync(realpathSync(p));
    if (!st.isFile() || st.ino !== again.ino || st.dev !== again.dev || realpathSync(p) !== real) { res.writeHead(404).end(); return; }
    res.writeHead(200, { "content-type": TYPES[extname(real).toLowerCase()] || "application/octet-stream" }).end(readFileSync(fd));
  } catch {
    res.writeHead(404).end();
  } finally {
    closeSync(fd);
  }
});

const SAMPLE = `async (fps, dur, findScene, names) => {
  const own = (o, k) => (o && Object.hasOwn(o, k) ? o[k] : undefined);
  const g = (k) => (own(window, k) !== undefined || !Object.hasOwn(names, k) ? own(window, k) : own(window, names[k]));
  const ud = (o, k) => { const u = o && o.userData; if (!u) return undefined; return own(u, k) !== undefined || !Object.hasOwn(names, k) ? own(u, k) : own(u, names[k]); };
  for (let i = 0; i < 600 && !(window.__film && window.__film.ready); i++) await new Promise((r) => setTimeout(r, 100));
  if (!window.__film) return { error: "the page has no window.__film" };
  const timeout = new Promise((r) => setTimeout(() => r("timeout"), 120000));
  if ((await Promise.race([window.__film.ready, timeout])) === "timeout" || !window.__film.render) return { error: "the film did not finish building (window.__film.render is not set)" };
  let S = g("__pvScene"), C = g("__pvCamera");
  if (findScene) {
    window.__film.render(0);
    let best = null;
    for (const [s, v] of (window.__pvTraceSeen || new Map())) if (!best || v.n > best.n) best = { s, c: v.camera, n: v.n };
    if (best) { S = best.s; C = best.c; }
  }
  if (!S || !C) return { error: "the film does not expose window.__pvScene and window.__pvCamera (the starter sets both after building the scene)" };
  const V = S.position.constructor, Q = S.quaternion.constructor;
  const objs = []; S.traverse((o) => { if (o !== S && !o.isLight && !o.isCamera) objs.push(o); });
  const n = Math.floor(dur * fps) + 1, F = 13;
  const data = objs.map(() => new Float32Array(n * F)), first = objs.map(() => null), moved = objs.map(() => false);
  // an object whose own transform never changes still moves on screen when the camera moves: kept, marked static
  const firstScr = objs.map(() => null), onScreenMoved = objs.map(() => false);
  const cam = new Float32Array(n * 7);
  const lbls = [...document.querySelectorAll(".lbl")], lab = lbls.map(() => new Float32Array(n * 4));
  const p = new V(), q = new Q(), s = new V(), sp = new V();
  // the stage kit's marks: each phone screen made by makePhoneScreen (its uOpen at every sample and its longest run of
  // samples with no change of place while on screen), and each floor (a flat mesh lying near level, 8 units or more
  // across) with whether backdropDepth sent its depth to the far plane
  const mat = (o) => (Array.isArray(o.material) ? o.material[0] : o.material);
  const screens = objs.filter((o) => ud(o, "pv") === "phone-screen" && mat(o) && mat(o).uniforms && mat(o).uniforms.uOpen)
    .map((o) => ({ o, open: [], still: 0, run: 0, last: null }));
  const isFloor = (o) => {
    if (!o.isMesh || !o.geometry || !mat(o)) return false;
    if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
    const bb = o.geometry.boundingBox;
    o.getWorldScale(s);
    const d = [(bb.max.x - bb.min.x) * Math.abs(s.x), (bb.max.y - bb.min.y) * Math.abs(s.y), (bb.max.z - bb.min.z) * Math.abs(s.z)];
    const thin = d.indexOf(Math.min(...d));
    if (!(d[thin] <= 0.01 * Math.max(...d)) || Math.min(...d.filter((_, j) => j !== thin)) < 8) return false;
    o.getWorldQuaternion(q);
    return Math.abs(new V(thin === 0 ? 1 : 0, thin === 1 ? 1 : 0, thin === 2 ? 1 : 0).applyQuaternion(q).y) > 0.7;
  };
  // a prop the stage kit's touchProp places (userData.pvTouch.at, where it touches): each time it comes to that place
  // from away and is nearest it, measured from its own traced position, is a touch the picture made. Only a prop that
  // can be seen counts: visible through its whole ancestor chain, holding at least one visible mesh, its touch place
  // inside the frame. A prop that never left its touch place (rest and touch places together, no taps) made no touch
  const touches = [], nearest = new Map(), away = new Set(), TOUCH_WITHIN = 0.05;
  const seen = (o) => { for (let a = o; a; a = a.parent) if (!a.visible) return false; return true; };
  const holdsMesh = (o) => { let m = false; o.traverse((c) => { if (c.isMesh && seen(c)) m = true; }); return m; };
  let floors = null;
  // an overlay the stage kit's frameInItem placed (userData.pvFrame {item, border}; in this scene or listed in
  // window.__framedOverlays, so one in a second scene or a render target's scene counts too): its geometry's box, carried
  // into the item's own space at every sample, as a rectangle over the item's face, with its effective opacity while it
  // and the item are seen and both sit in this scene or one the renderer was given at that sample (a listed overlay in
  // no drawn scene is never shown). The opacity is the material's opacity times a uOpacity uniform only for a material
  // flagged transparent (three.js draws any other one opaque), 1 otherwise, and 0 when it is hidden or writes no colour
  const framed = (o) => o && ud(o, "pvFrame") && ud(o, "pvFrame").item && ud(o, "pvFrame").item.geometry && o.geometry;
  const frames = [...new Set([...objs, ...(Array.isArray(window.__framedOverlays) ? window.__framedOverlays : [])])].filter(framed)
    .slice(0, 20).map((o) => ({ o, it: ud(o, "pvFrame").item, rows: new Float32Array(n * 5) }));
  const opacity = (m) => {
    if (!m || m.visible === false || m.colorWrite === false) return 0;
    if (m.transparent !== true) return 1;
    const u = m.uniforms && m.uniforms.uOpacity && m.uniforms.uOpacity.value;
    return Number(m.opacity) * (typeof u === "number" ? u : 1);
  };
  const rootOf = (o) => { let a = o; while (a.parent) a = a.parent; return a; };
  const inDrawn = (o) => { const r = rootOf(o); return r === S || (window.__traceDrawn instanceof Set && window.__traceDrawn.has(r)); };
  const fp = new V();
  const faceBox = (g) => { if (!g.boundingBox) g.computeBoundingBox(); return g.boundingBox; };
  // an item's face (the item frameInItem framed an overlay in, or a mesh markItemFace marked) and each phone screen: the
  // pixel box its geometry's box projects to at every sample, [x0, y0, x1, y1, shown], shown 1 while it is seen, in
  // this scene or a drawn one, and wholly in front of the camera (the closing-staging check reads them)
  const faces = [...new Set([...frames.map((fr) => fr.it), ...objs.filter((o) => ud(o, "pvFace") === true && o.geometry)])]
    .slice(0, 20).map((o) => ({ o, rows: new Float32Array(n * 5) }));
  const screenRects = screens.map(() => new Float32Array(n * 5));
  // a named object (the stage kit's markProp): the pixel box its drawn meshes project to at every sample, [x0, y0, x1,
  // y1, shown], shown 1 while at least one of them is seen, in front of the camera and in a drawn scene. A glow or
  // shadow mesh (additive, or userData.pvNoBox) and one faded out are left out of the box
  const props = objs.filter((o) => { const mk = ud(o, "pvProp"); return mk && typeof mk.name === "string"; }).slice(0, 40)
    .map((o) => ({ o, rows: new Float32Array(n * 5) }));
  const propBox = (o) => {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, any = false;
    o.traverse((m) => {
      if (!(m.isMesh || m.isSprite) || !m.geometry || ud(m, "pvNoBox") || !seen(m)) return;
      const mm = mat(m);
      if (!mm || mm.blending === 2 || !(opacity(mm) > 0.05)) return;
      const b = faceBox(m.geometry);
      let front = true, a0 = Infinity, b0 = Infinity, a1 = -Infinity, b1 = -Infinity;
      for (const cx of [b.min.x, b.max.x]) for (const cy of [b.min.y, b.max.y]) for (const cz of [b.min.z, b.max.z]) {
        fp.set(cx, cy, cz).applyMatrix4(m.matrixWorld).project(C);
        if (!(fp.z > -1 && fp.z < 1)) front = false;
        const x = (fp.x + 1) / 2 * ${W}, y = (1 - fp.y) / 2 * ${H};
        a0 = Math.min(a0, x); b0 = Math.min(b0, y); a1 = Math.max(a1, x); b1 = Math.max(b1, y);
      }
      if (!front) return;
      any = true; x0 = Math.min(x0, a0); y0 = Math.min(y0, b0); x1 = Math.max(x1, a1); y1 = Math.max(y1, b1);
    });
    return any && inDrawn(o) ? [x0, y0, x1, y1, 1] : [0, 0, 0, 0, 0];
  };
  const pixelBox = (o) => {
    const b = faceBox(o.geometry);
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity, front = true;
    for (const cx of [b.min.x, b.max.x]) for (const cy of [b.min.y, b.max.y]) for (const cz of [b.min.z, b.max.z]) {
      fp.set(cx, cy, cz).applyMatrix4(o.matrixWorld).project(C);
      if (!(fp.z > -1 && fp.z < 1)) front = false;
      const x = (fp.x + 1) / 2 * ${W}, y = (1 - fp.y) / 2 * ${H};
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
    return [x0, y0, x1, y1, front && seen(o) && inDrawn(o) ? 1 : 0];
  };
  for (let i = 0; i < n; i++) {
    const t = Math.min(i / fps, dur);
    if (window.__traceDrawn instanceof Set) window.__traceDrawn.clear();
    await window.__film.render(t);
    S.updateMatrixWorld(true); C.updateMatrixWorld(true);
    C.getWorldPosition(p); C.getWorldQuaternion(q);
    cam.set([p.x, p.y, p.z, q.x, q.y, q.z, q.w], i * 7);
    objs.forEach((o, k) => {
      let vis = true; for (let a = o; a; a = a.parent) if (!a.visible) { vis = false; break; }
      o.getWorldPosition(p); o.getWorldQuaternion(q); o.getWorldScale(s);
      sp.copy(p).project(C);
      const inFront = sp.z < 1 && sp.z > -1;
      const row = [p.x, p.y, p.z, q.x, q.y, q.z, q.w, s.x, s.y, s.z, (sp.x + 1) / 2 * ${W}, (1 - sp.y) / 2 * ${H},
        vis && inFront && Math.max(Math.abs(s.x), Math.abs(s.y), Math.abs(s.z)) > 1e-3 ? 1 : 0];
      data[k].set(row, i * F);
      const local = [o.position.x, o.position.y, o.position.z, o.quaternion.x, o.quaternion.y, o.quaternion.z, o.quaternion.w,
        o.scale.x, o.scale.y, o.scale.z, o.visible ? 1 : 0].join(",");
      if (first[k] === null) first[k] = local; else if (local !== first[k]) moved[k] = true;
      if (row[12]) {
        if (firstScr[k] === null) firstScr[k] = [row[10], row[11]];
        else if (Math.abs(row[10] - firstScr[k][0]) > 0.5 || Math.abs(row[11] - firstScr[k][1]) > 0.5) onScreenMoved[k] = true;
      }
    });
    for (const o of objs) {
      const at = ud(o, "pvTouch") && ud(o, "pvTouch").at;
      let d = Infinity;
      if (Array.isArray(at) && at.length === 3 && at.every(Number.isFinite)) {
        d = Math.hypot(o.position.x - at[0], o.position.y - at[1], o.position.z - at[2]);
        if (d > TOUCH_WITHIN) away.add(o);
        sp.set(at[0], at[1], at[2]);
        if (o.parent) o.parent.localToWorld(sp);
        sp.project(C);
        if (!(seen(o) && holdsMesh(o) && Math.abs(sp.x) < 1 && Math.abs(sp.y) < 1 && Math.abs(sp.z) < 1)) d = Infinity;
      }
      const run = nearest.get(o);
      if (d <= TOUCH_WITHIN && away.has(o)) { if (!run || d < run.d) nearest.set(o, { t, d }); }
      else if (run) { touches.push(run.t); nearest.delete(o); }
    }
    if (floors === null) floors = objs.filter(isFloor).map((o) => ({ o, n: 0, spans: [] }));
    for (const f of floors) {
      const b = ud(mat(f.o), "pvBackdrop");
      if (b && !(b.value < 1)) continue;
      f.n++;
      const last = f.spans[f.spans.length - 1];
      if (last && t - last[1] <= 1.5 / fps) last[1] = t; else f.spans.push([t, t]);
    }
    for (const fr of frames) {
      fr.it.updateWorldMatrix(true, true);
      const ob = faceBox(fr.o.geometry), ib = faceBox(fr.it.geometry), inv = fr.it.matrixWorld.clone().invert();
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const cx of [ob.min.x, ob.max.x]) for (const cy of [ob.min.y, ob.max.y]) for (const cz of [ob.min.z, ob.max.z]) {
        fp.set(cx, cy, cz).applyMatrix4(fr.o.matrixWorld).applyMatrix4(inv);
        x0 = Math.min(x0, fp.x); y0 = Math.min(y0, fp.y); x1 = Math.max(x1, fp.x); y1 = Math.max(y1, fp.y);
      }
      const iw = ib.max.x - ib.min.x || 1, ih = ib.max.y - ib.min.y || 1, op = opacity(mat(fr.o));
      fr.rows.set([(x0 - ib.min.x) / iw, (y0 - ib.min.y) / ih, (x1 - ib.min.x) / iw, (y1 - ib.min.y) / ih,
        seen(fr.o) && seen(fr.it) && inDrawn(fr.o) && inDrawn(fr.it) && Number.isFinite(op) ? op : 0], i * 5);
    }
    for (const f of faces) f.rows.set(pixelBox(f.o), i * 5);
    screens.forEach((sc, k) => screenRects[k].set(pixelBox(sc.o), i * 5));
    for (const pr of props) pr.rows.set(propBox(pr.o), i * 5);
    for (const sc of screens) {
      sc.open.push(Math.round(mat(sc.o).uniforms.uOpen.value * 1000) / 1000);
      let vis = true; for (let a = sc.o; a; a = a.parent) if (!a.visible) { vis = false; break; }
      sc.o.getWorldPosition(p); sc.o.getWorldQuaternion(q); sp.copy(p).project(C);
      const now = vis && Math.abs(sp.x) < 1 && Math.abs(sp.y) < 1 && Math.abs(sp.z) < 1 ? [p.x, p.y, p.z, q.x, q.y, q.z, q.w] : null;
      sc.run = now && sc.last && now.every((v, j) => Math.abs(v - sc.last[j]) < 1e-6) ? sc.run + 1 : 0;
      sc.still = Math.max(sc.still, sc.run); sc.last = now;
    }
    lbls.forEach((el, k) => {
      const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
      const m = cs.transform && cs.transform !== "none" ? new DOMMatrixReadOnly(cs.transform) : null;
      lab[k].set([r.left + r.width / 2, r.top + r.height / 2, m ? Math.atan2(m.b, m.a) : 0, Number(cs.opacity)], i * 4);
    });
  }
  const b64 = (a) => { const u = new Uint8Array(a.buffer); let s = ""; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };
  const keep = objs.map((o, k) => k).filter((k) => moved[k] || onScreenMoved[k]);
  // each kept object's ancestors by their trace names (a gate that exempts an object exempts what it carries), and
  // whether it or anything under it is a mesh, sprite, line or points with geometry (something drawn)
  const nameOf = new Map(objs.map((o, k) => [o, o.name || o.type + "#" + k]));
  const ancestors = (o) => { const a = []; for (let x = o.parent; x && x !== S; x = x.parent) if (nameOf.has(x)) a.push(nameOf.get(x)); return a; };
  const drawn = (o) => { let d = false; o.traverse((c) => { if ((c.isMesh || c.isSprite || c.isLine || c.isPoints) && c.geometry) d = true; }); return d; };
  return { fps, width: ${W}, height: ${H}, samples: n, fields: ["px", "py", "pz", "qx", "qy", "qz", "qw", "sx", "sy", "sz", "screen_x", "screen_y", "visible"],
    objects: keep.map((k) => ({ name: nameOf.get(objs[k]), type: objs[k].type, static: !moved[k], ancestors: ancestors(objs[k]),
      drawn: drawn(objs[k]), data: b64(data[k]) })),
    camera: b64(cam), labels: lbls.map((el, k) => ({ name: el.id || el.textContent.trim().slice(0, 40), data: b64(lab[k]) })),
    stage: { kit: typeof g("__pvKit") === "number" ? g("__pvKit") : null,
      touches: [...touches, ...[...nearest.values()].map((r) => r.t)].slice(0, 100).sort((a, b) => a - b),
      phone_screens: screens.map((sc, k) => ({ name: sc.o.name || "phone-screen", open: sc.open, longest_still_s: sc.still / fps,
        rects: b64(screenRects[k]) })),
      faces: faces.map((f) => ({ name: f.o.name || "item", data: b64(f.rows) })),
      props: props.map((pr) => { const mk = ud(pr.o, "pvProp"), inside = [];
        for (let a = pr.o.parent; a; a = a.parent) { const am = ud(a, "pvProp"); if (am && typeof am.name === "string") inside.push(am.name); }
        return { name: mk.name.slice(0, 80), over: (Array.isArray(mk.over) ? mk.over : []).slice(0, 20).map((x) => String(x).slice(0, 80)),
          bleed: mk.bleed === true, inside, data: b64(pr.rows) }; }),
      floors: (floors || []).map((f) => { const b = ud(mat(f.o), "pvBackdrop");
        const scenery = b && Array.isArray(b.scenery) ? b.scenery.filter((s) => Array.isArray(s) && s.length === 2 && s.every(Number.isFinite)).map((s) => [s[0], s[1]]) : [];
        return { name: f.o.name || f.o.type, backdrop: Boolean(b), true_depth_frac: f.n / n, true_depth_spans: f.spans, scenery }; }),
      frames: frames.map((fr) => { const ib = faceBox(fr.it.geometry);
        return { name: fr.o.name || "overlay", item: fr.it.name || "item", border: Number(ud(fr.o, "pvFrame").border),
          size: [ib.max.x - ib.min.x, ib.max.y - ib.min.y], data: b64(fr.rows) }; }) } };
}`;

async function main() {
  // a headless host runs the trace as a non-root user, so Chrome keeps its sandbox (references/headless.md)
  if (process.env.PROMOSKILL_HEADLESS === "1" && process.getuid?.() === 0) throw new Error("headless mode: refusing to run the trace as root");
  if (process.env.PROMOSKILL_HEADLESS === "1" && process.env.PROMOSKILL_TRACE_NO_SANDBOX) throw new Error("headless mode: PROMOSKILL_TRACE_NO_SANDBOX is for the CI test wrapper only");
  const chrome = chromePath();
  if (!chrome) throw new Error("no Chrome found: set CHROME_BIN");
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const port = server.address().port;
  const profile = mkdtempSync(join(tmpdir(), "pv-trace-chrome-"));
  const flags = ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check",
    "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--mute-audio", "--autoplay-policy=no-user-gesture-required", `--window-size=${W},${H}`,
    // no network but the film's own server: names other than 127.0.0.1 do not resolve, and everything else (IP
    // literals included) goes to a proxy that is not there; loopback never uses a proxy
    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=127.0.0.1",
    "--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-pings",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    // macOS: never touch the user's keychain; under a HOME with no login keychain the lookup blocks every page load
    "--use-mock-keychain",
    // Chrome's sandbox needs user namespaces, which Linux CI runners do not give it: only the CI test wrapper sets this
    // switch (a stray CI variable does not); everywhere else the sandbox stays on
    ...(process.platform === "linux" && process.env.PROMOSKILL_TRACE_NO_SANDBOX === "1" ? ["--no-sandbox"] : [])];
  const proc = spawn(chrome, flags, { stdio: ["ignore", "ignore", "pipe"] });
  let ws;
  const stop = () => { try { if (ws) ws.close(); } catch { /* closed */ } proc.kill("SIGKILL"); server.closeAllConnections(); server.close();
    try { rmSync(profile, { recursive: true, force: true, maxRetries: 20, retryDelay: 100 }); } catch { /* Chrome still closing: its temp profile is left */ } };
  for (const s of ["SIGINT", "SIGTERM"]) process.on(s, () => { stop(); process.exit(1); });  // never leave Chrome running
  process.on("uncaughtException", (e) => { console.error(`trace failed: ${e.message}`); stop(); process.exit(1); });
  try {
    let dev = null;
    for (let i = 0; i < 200 && !dev; i++) {
      const f = join(profile, "DevToolsActivePort");
      if (existsSync(f)) { const l = readFileSync(f, "utf8").split("\n"); if (l[0]) dev = Number(l[0]); }
      if (!dev) await new Promise((r) => setTimeout(r, 100));
    }
    if (!dev) throw new Error("Chrome did not start");
    const target = await (await fetch(`http://127.0.0.1:${dev}/json/new?about:blank`, { method: "PUT" })).json();
    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
    let id = 0;
    const waiting = new Map();
    let loaded;
    const load = new Promise((r) => { loaded = r; });
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      if (msg.method === "Page.loadEventFired") loaded();
      if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); }
    };
    const send = (method, params = {}) => new Promise((r) => { id += 1; waiting.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
    await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: 1, mobile: false });
    await send("Page.enable");
    await send("Page.navigate", { url: `http://127.0.0.1:${port}/index.html` });
    await Promise.race([load, new Promise((r) => setTimeout(r, 60_000))]);
    const res = await send("Runtime.evaluate", { expression: `(${SAMPLE})(${FPS}, ${DUR}, ${args["find-scene"] ? "true" : "false"}, ${JSON.stringify(NAMES)})`,
      awaitPromise: true, returnByValue: true, timeout: 1_700_000 });
    if (res.error) throw new Error(JSON.stringify(res.error));
    if (res.result.exceptionDetails) throw new Error(res.result.exceptionDetails.exception?.description || "the page threw");
    const out = res.result.result.value;
    if (!out || out.error) throw new Error(out ? out.error : "no trace returned");
    out.cuts = TIMING.cuts || [];
    writeFileSync(resolve(args.out), JSON.stringify(out));
    console.log(JSON.stringify({ out: resolve(args.out), samples: out.samples, objects: out.objects.length, labels: out.labels.length }));
  } finally {
    stop();
  }
}

main().then(() => process.exit(0), (e) => { console.error(`trace failed: ${e.message}`); process.exit(1); });
