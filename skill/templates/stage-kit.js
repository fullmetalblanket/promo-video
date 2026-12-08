// promo-video stage kit: the shared pieces of the first approved films.
// new_film.py puts a copy in every film at src/stage-kit.js, and film.js imports it.
// Every value depends only on the film time t in seconds: there are no clocks or requestAnimationFrame calls,
// randomness is always seeded, and nothing loads once setup is over (the HyperFrames seek contract; read
// hyperframes-core live for the current rules).
/* global window, document, Image, console */
import * as THREE from "three";

export const PI = Math.PI;

// Version 2 is the kit with the end-card stinger's hold, the one phone screen, the gentle float and the far-plane stage
// layer. The version relaxes no check and changes no command: only the job file's `older_film: true` marks a film as
// built before this kit. A copy of this file with no version only adds a hint to a failing check's message
// (references/qa.md, Films built before the stinger).
export const KIT_VERSION = 2;
if (typeof window !== "undefined") window.__pvKit = KIT_VERSION;

// Easing names used by K(): "io" is the default (premium long-tail ease, MO-5).
export const E = {
  lin: (x) => x,
  io: (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2),
  ios: (x) => -(Math.cos(PI * x) - 1) / 2,
  o: (x) => 1 - Math.pow(1 - x, 3),
  o5: (x) => 1 - Math.pow(1 - x, 5),
  oe: (x) => (x >= 1 ? 1 : 1 - Math.pow(2, -10 * x)),
  i: (x) => x * x * x,
  i2: (x) => x * x,
  // a soft overshoot (back-out, c 1.3) for a pop-in: at most 2 uses per film (MO-6; the brand icon and one check mark)
  ob: (x) => { const c = 1.3; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); },
};
export const lerp = (a, b, u) => a + (b - a) * u;
export const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));

// Keyframes: K(t, [[t0, v0], [t1, v1, "o"], ...]); values may be numbers or arrays.
export function K(t, keys) {
  if (t <= keys[0][0]) return keys[0][1];
  for (let i = 1; i < keys.length; i++) {
    const [t1, v1, e] = keys[i];
    if (t <= t1) {
      const [t0, v0] = keys[i - 1];
      const u = E[e || "io"]((t - t0) / (t1 - t0));
      return Array.isArray(v0) ? v0.map((a, k) => lerp(a, v1[k], u)) : lerp(v0, v1, u);
    }
  }
  return keys[keys.length - 1][1];
}

// Visible window with fade in and out (labels fade up roughly 0.5 s into the new shot, MO-1).
export const win = (t, a, b, fi = 0.4, fo = 0.4) => clamp((t - a) / fi) * clamp((b - t) / fo);

// The motion vocabulary of the approved films (house taste MO-6). Each returns keyframes or a value for film time t.
// An entrance: from 2.5-3.5 units off-frame to its pose, ease o, 0.9-2.2 s.
export const enter = (t0, from, to, dur = 1.3) => [[t0, from], [t0 + dur, to, "o"]];
// Pose to pose: io, 0.7-1.4 s.
export const pose = (t0, from, to, dur = 1.0) => [[t0, from], [t0 + dur, to, "io"]];
// A hold that never freezes: a linear drift of 0.05-0.15 units over the hold.
export const hold = (t0, t1, at, drift) => [[t0, at], [t1, at.map((v, k) => v + drift[k]), "lin"]];
// The exit: i2 over 0.95 s, 9.5 units, with a 0.5 rad yaw.
export const exit = (t0, from, dir = [-1, 0, 0]) => [[t0, from], [t0 + 0.95, from.map((v, k) => v + 9.5 * dir[k]), "i2"]];
export const exitYaw = (t0, yaw0 = 0) => [[t0, yaw0], [t0 + 0.95, yaw0 + 0.5, "i2"]];
// The turn-over: one flip of exactly pi in 1.0 s, io.
export const turnOver = (t0, yaw0 = 0, dir = -1) => [[t0, yaw0], [t0 + 1.0, yaw0 + dir * PI, "io"]];
// Camera sway in a hold: amplitude 0.02-0.035 units at 0.23-0.37 rad/s per axis.
export const sway = (t) => [Math.sin(t * 0.37) * 0.035, Math.sin(t * 0.29 + 1.3) * 0.022, Math.sin(t * 0.23 + 0.5) * 0.03];
// A hand-held phone: at most 0.016 rad and 0.02 units, at 0.6-1.7 rad/s.
export const handHeld = (t) => ({
  pos: [Math.sin(t * 0.9) * 0.02, Math.sin(t * 1.1 + 2.0) * 0.016, 0],
  rot: [Math.sin(t * 0.93) * 0.012, Math.sin(t * 0.7 + 0.5) * 0.016, Math.sin(t * 0.6) * 0.014],
});
// A hung item's swing: sin(3.7-4.2 rad/s) x 0.02-0.035 rad, easing to zero by the tap (never swinging into it).
export const hungSwing = (t, tap, w = 3.9, amp = 0.022, settle = 1.2) => Math.sin(t * w) * amp * clamp((tap - t) / settle);
// The touch: three additive rings 0.2 s apart, 1.0 s each (age 0..1 of ring i, or -1 when not showing); flash 0.07-0.13.
export const ringAge = (t, tap, i) => { const u = (t - (tap + i * 0.2)) / 1.0; return u >= 0 && u < 1 ? u : -1; };
export const flash = (t, tap, peak = 0.1) => K(t, [[tap, 0], [tap + 0.05, peak, "o"], [tap + 0.45, 0, "o"]]);
// A screen change: an opaque 0.4 s io slide (0..1), never a cross-fade.
export const slide = (t, t0) => E.io(clamp((t - t0) / 0.4));
// A label: fades in 0.5 s and out 0.32 s, rising 22 px and settling in 0.65 s with o.
export const label = (t, a, b) => ({ opacity: win(t, a, b, 0.5, 0.32), y: 22 * (1 - E.o(clamp((t - a) / 0.65))) });
// The beat kick (operator music only): a camera offset of amplitude 0.008 x the hit envelope, never a jump.
export const kick = (t, env) => [Math.sin(t * 71.0) * 0.008 * env, Math.cos(t * 83.0) * 0.008 * env, 0];
// The gentle float (MO-7): neither phone nor item ever stands completely still. Add pos and rot to the prop's pose in every
// shot. `level` is 1 away from a touch and 0 at one (floatLevel), where 0.3 of the float is still left. In an AR
// video shot give the item, the phone and the camera the same float (one phase) and parent the AR overlay to the
// item, which keeps what the phone shows pinned to the item.
export const gentleFloat = (t, level = 1, phase = 0) => {
  const k = 0.3 + 0.7 * clamp(level);
  return {
    pos: [Math.sin(t * 0.55 + 1.0 + phase) * 0.005 * k, Math.sin(t * 0.8 + phase) * 0.007 * k, 0],
    rot: [Math.sin(t * 0.6 + phase) * 0.008 * k, Math.sin(t * 0.5 + phase) * 0.012 * k, 0],
  };
};
// The declared taps (plan.json "taps", TIMING.taps): the one clock for a touch and its sound (MU-10). tapTimes gives
// their film seconds (all, or one kind's: "phone" or a brand pack's own kind). tapContact(t, tap) is 0 away from a
// touch, rising over `lead` s to 1 on `tap` and back to 0 in `back` s. touchProp places the prop that touches (the
// phone): at `rest` away from every tap in `taps`, at `at` on each, by that contact, and marks it with where it
// touches. scripts/qa/trace.mjs measures when the marked prop is actually nearest that place, and run_qa.py holds
// those times against the declared taps (tap-touches): a touch drawn at another time, or without touchProp, fails.
export const tapTimes = (timing, kind) => ((timing && timing.taps) || []).filter((x) => !kind || x.kind === kind).map((x) => x.t);
export const tapContact = (t, tap, lead = 0.35, back = 0.45) =>
  t <= tap ? E.io(clamp((t - (tap - lead)) / lead)) : 1 - E.io(clamp((t - tap) / back));
export function touchProp(obj, t, taps, rest, at, lead, back) {
  const c = taps.reduce((m, tap) => Math.max(m, tapContact(t, tap, lead, back)), 0);
  obj.position.set(lerp(rest[0], at[0], c), lerp(rest[1], at[1], c), lerp(rest[2], at[2], c));
  obj.userData.pvTouch = { at: [at[0], at[1], at[2]] };
  return c;
}
// 1 away from every touch; eases to 0 over `lead` s into each touch time, stays there `hold` s, and is back in `back` s.
export const floatLevel = (t, touches = [], lead = 0.7, hold = 0.35, back = 0.8) => touches.reduce((m, c) =>
  Math.min(m, t <= c ? 1 - E.io(clamp((t - (c - lead)) / lead)) : E.io(clamp((t - c - hold) / back))), 1);

// An overlay framed by the item it plays on, the way a frame holds a picture: `overlay` (a mesh, e.g. a video plane) is sized to
// the item mesh's face inside `border` (a fraction of the face's shorter side), laid just in front of it and made its
// child, so it stays locked to the item (MO-7). A known picture size is cropped to cover the face, never stretched; a
// video whose size is not known yet is cropped again when its metadata loads. Both are marked and the overlay is listed
// in window.__framedOverlays, so the motion trace (trace.mjs) records, at every sample, where the overlay sits on the item's face, for a
// pack's inner-fill rule, in the main scene, a second scene or one drawn into a render target (a scene the renderer is
// given; an overlay in none is recorded as not shown). List every window it plays in under the qa-plan key that rule names,
// with the same border.
//   frameInItem(item, clip, { border: 0.034 });
export function frameInItem(item, overlay, { border = 0.03, lift = 0.002 } = {}) {
  item.geometry.computeBoundingBox();
  overlay.geometry.computeBoundingBox();
  const ib = item.geometry.boundingBox, ob = overlay.geometry.boundingBox;
  const w = ib.max.x - ib.min.x, h = ib.max.y - ib.min.y, b = border * Math.min(w, h);
  const fw = w - 2 * b, fh = h - 2 * b, ow = ob.max.x - ob.min.x || 1, oh = ob.max.y - ob.min.y || 1;
  overlay.scale.set(fw / ow, fh / oh, 1);
  overlay.quaternion.identity();
  overlay.position.set((ib.min.x + ib.max.x) / 2 - ((ob.min.x + ob.max.x) / 2) * (fw / ow),
    (ib.min.y + ib.max.y) / 2 - ((ob.min.y + ob.max.y) / 2) * (fh / oh), ib.max.z + lift);
  const map = overlay.material && overlay.material.map, img = map && map.image;
  const crop = () => {
    const pw = img && (img.videoWidth || img.naturalWidth || img.width), ph = img && (img.videoHeight || img.naturalHeight || img.height);
    if (!(pw && ph)) return;
    const a = pw / ph / (fw / fh);
    map.repeat.set(a > 1 ? 1 / a : 1, a > 1 ? 1 : a);
    map.offset.set((1 - map.repeat.x) / 2, (1 - map.repeat.y) / 2);
  };
  crop();
  if (img && typeof img.addEventListener === "function") img.addEventListener("loadedmetadata", crop);
  item.add(overlay);
  overlay.userData.pvFrame = { item, border };
  item.userData.pvFrame = { overlay, border };
  if (typeof window !== "undefined") (window.__framedOverlays = window.__framedOverlays || []).push(overlay);
  return overlay;
}

// Marks a mesh as the item's face for the motion trace, for an item frameInItem does not frame: the closing-staging
// check measures where the face's box is on screen halfway through the name line.
export function markItemFace(mesh) {
  mesh.userData.pvFace = true;
  return mesh;
}

// A named object for layout QA (CO-7): the phone, the item, a card, an icon group. scripts/qa/trace.mjs records the
// box each marked object's drawn meshes project to at every sample, and run_qa.py holds every frame of the contact
// sheet to it: each named object sits at least 3% of the frame in from every edge (prop-margins) and no two overlap
// (prop-overlap). `over` names the objects this one is meant to overlap (the phone over the item it taps, a seal over
// the item it closes); `bleed: true` marks one meant to run off the frame (a wall, a backdrop piece), which the edge
// check then leaves alone. An object inside another named object (a chip on an item) is part of it and may overlap
// it. A glow, shadow or haze mesh inside a named object is left out of its box when it is additive or carries
// userData.pvNoBox.
//   markProp(phone, "phone", { over: ["item"] });
export function markProp(obj, name, { over = [], bleed = false } = {}) {
  obj.userData.pvProp = { name: String(name), over: over.map(String), bleed: Boolean(bleed) };
  return obj;
}

// The pixel box [x0, y0, x1, y1] the drawn meshes of `obj` project to through `cam` on a W x H frame, as the trace
// measures a named object, or null when nothing of it is drawn. Call it after the object and the camera are posed.
const _sb = new THREE.Vector3();
export function screenBox(obj, cam, W, H) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  obj.updateWorldMatrix(true, true);
  cam.updateMatrixWorld();
  obj.traverse((m) => {
    if (!(m.isMesh || m.isSprite) || !m.geometry || m.userData.pvNoBox) return;
    for (let a = m; a; a = a.parent) if (!a.visible) return;
    const mat = Array.isArray(m.material) ? m.material[0] : m.material;
    if (!mat || mat.visible === false || mat.blending === THREE.AdditiveBlending || (mat.transparent && mat.opacity <= 0.05)) return;
    if (!m.geometry.boundingBox) m.geometry.computeBoundingBox();
    const b = m.geometry.boundingBox;
    for (const cx of [b.min.x, b.max.x]) for (const cy of [b.min.y, b.max.y]) for (const cz of [b.min.z, b.max.z]) {
      _sb.set(cx, cy, cz).applyMatrix4(m.matrixWorld).project(cam);
      const x = ((_sb.x + 1) / 2) * W, y = ((1 - _sb.y) / 2) * H;
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
  });
  return x1 > x0 ? [x0, y0, x1, y1] : null;
}

// The clear space for one more graphic beside the objects already in a shot: `boxes` are their pixel boxes
// (screenBox). The slots run along `axis`: "x" (left of the first object, between each pair, right of the last), the
// default on a wide frame, or "y" (above, between, below), the default on a tall one. Across the axis a slot spans
// `band` ([from, to] px: beside one object, its own height) or, with none, the picture band [top, bottom] (fractions
// of the height: under the top safe line, over the captions). `prefer` names a slot ("between", "left", "right",
// "above", "below"); when it is not named or is under `min` px the widest slot is used. Every slot stays `margin` (a
// fraction of the frame's shorter side, 0.05) in from the frame edge and `pad` px clear of each object. Returns
// { x0, y0, x1, y1, cx, cy, w, h, name, axis } in pixels, or null when no slot is at least `min` px.
export function clearSlot(W, H, boxes, { prefer = null, axis = null, band = null, margin = 0.05, pad = null, top = 0.06, bottom = 0.8, min = 80 } = {}) {
  const along = axis || (H > W ? "y" : "x"), m = margin * Math.min(W, H), p = pad === null ? 0.06 * Math.min(W, H) : pad;
  const picture = [Math.max(m, top * H), Math.min(H - m, bottom * H)];
  const [lo, hi] = along === "y" ? picture : [m, W - m];
  const a = along === "y" ? 1 : 0, bs = boxes.filter(Boolean).map((b) => [b[a], b[a + 2]]).sort((u, v) => u[0] - v[0]);
  const names = along === "y" ? ["above", "between", "below"] : ["left", "between", "right"], slots = [];
  let at = lo;
  bs.forEach((b, i) => {
    slots.push({ from: at, to: Math.min(hi, b[0] - p), name: i === 0 ? names[0] : names[1] });
    at = Math.max(at, b[1] + p);
  });
  slots.push({ from: at, to: hi, name: bs.length ? names[2] : names[1] });
  const size = (s) => s.to - s.from, ok = slots.filter((s) => size(s) >= min);
  if (!ok.length) return null;
  const s = ok.find((x) => x.name === prefer) || ok.reduce((u, v) => (size(v) > size(u) ? v : u));
  const cross = band ? [Math.max(m, band[0]), Math.min((along === "y" ? W : H) - m, band[1])] : along === "y" ? [m, W - m] : picture;
  const r = along === "y" ? { x0: cross[0], x1: cross[1], y0: s.from, y1: s.to } : { x0: s.from, x1: s.to, y0: cross[0], y1: cross[1] };
  return { ...r, cx: (r.x0 + r.x1) / 2, cy: (r.y0 + r.y1) / 2, w: r.x1 - r.x0, h: r.y1 - r.y0, name: s.name, axis: along };
}

// Puts `obj` (a child of the scene) where the pixel (px, py) of a W x H frame meets the plane `dist` units in front
// of the camera, facing it, and returns how many pixels one world unit spans there (to size it).
const _pp = new THREE.Vector3(), _pd = new THREE.Vector3();
export function placeAtPixel(obj, cam, W, H, px, py, dist) {
  cam.updateMatrixWorld();
  _pp.set((px / W) * 2 - 1, 1 - (py / H) * 2, 0.5).unproject(cam);
  cam.getWorldDirection(_pd);
  const ray = _pp.sub(cam.position).normalize();
  obj.position.copy(cam.position).addScaledVector(ray, dist / Math.max(ray.dot(_pd), 1e-6));
  obj.quaternion.copy(cam.quaternion);
  return H / (2 * dist * Math.tan((cam.fov * PI) / 360));
}

// The "no app" sign: the store icons a film supplies (its own staged files, never redrawn), side by side beneath a
// single red crossed-out circle drawn here. It is a named object ("no-app"), so QA keeps it away from the frame edge and
// from all the other named objects. place() sets it in free space next to the shot's objects, on either cut: in the
// middle of the gap between the item and the phone, or beside one of them on its open side (one pad away from it,
// level with it when `band` names it), never under the phone and never against the edge.
//   const noApp = makeNoAppSign([T.storeA, T.storeB]);  scene.add(noApp.group);
//   ... in render(t), once the camera and props have their poses:
//   noApp.update(t, wordStart("no"), wordEnd("app,") + 0.9);
//   noApp.place(cam, W, H, [item, phone], { prefer: "between" });           // a wide cut
//   noApp.place(cam, W, H, [phone], { prefer: "left", axis: "x", band: phone });   // a tall cut: beside the phone
// update() fades it in over 0.45 s as the words start, draws the slash 0.3 s later and fades it out; it rises a
// little while it holds (no pop-in). place() sizes it to `size` px across (0.3 of the frame's shorter side), or the
// slot when that is smaller, and returns the slot it used, or null when there is no clear space (the sign is then
// hidden: make room in the layout rather than cover something).
export function makeNoAppSign(icons, { dist = 5.0 } = {}) {
  const group = new THREE.Group(), n = Math.max(icons.length, 1), gap = 0.12, span = n + (n - 1) * gap, R = (span + 0.5) / 2;
  group.name = "no-app";
  const tiles = icons.map((map, i) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map, transparent: true, depthWrite: false, depthTest: false }));
    m.position.x = -span / 2 + 0.5 + i * (1 + gap);
    m.renderOrder = 60;
    group.add(m);
    return m;
  });
  const cv = document.createElement("canvas"); cv.width = cv.height = 512;
  const g = cv.getContext("2d");
  g.strokeStyle = "#d8261c"; g.lineWidth = 30; g.beginPath(); g.arc(256, 256, 236, 0, 2 * PI); g.stroke();
  g.lineCap = "round"; g.beginPath(); g.moveTo(256 - 167, 256 - 167); g.lineTo(256 + 167, 256 + 167); g.stroke();
  const tx = new THREE.CanvasTexture(cv); tx.colorSpace = THREE.SRGBColorSpace;
  const slash = new THREE.Mesh(new THREE.PlaneGeometry(2 * R, 2 * R), new THREE.MeshBasicMaterial({ map: tx, transparent: true, depthWrite: false, depthTest: false }));
  slash.renderOrder = 61;
  group.add(slash);
  group.visible = false;
  markProp(group, "no-app");
  let rise = 0, grow = 1;
  function update(t, a, b) {
    const k = win(t, a, b, 0.45, 0.35);
    rise = 0.02 * clamp((t - a) / Math.max(b - a, 0.1));
    grow = 0.94 + 0.06 * E.o(clamp((t - a) / 0.7));
    group.visible = k > 0.003;
    for (const m of tiles) m.material.opacity = k;
    slash.material.opacity = k * E.o(clamp((t - a - 0.3) / 0.4));
  }
  function place(cam, W, H, others, { prefer = null, axis = null, band = null, margin = 0.05, pad = null, size = null } = {}) {
    if (!group.visible) return null;
    const want = size === null ? 0.3 * Math.min(W, H) : size, box = (o) => (Array.isArray(o) ? o : screenBox(o, cam, W, H));
    const bb = band ? box(band) : null, y = (axis || (H > W ? "y" : "x")) === "y";
    const slot = clearSlot(W, H, others.map(box), { prefer, axis, margin, pad, min: 0.5 * want, band: bb ? (y ? [bb[0], bb[2]] : [bb[1], bb[3]]) : null });
    if (!slot) { group.visible = false; return null; }
    const px = Math.min(want, slot.w, slot.h);
    // between two objects: the middle of the gap; beside one: a pad away from it, not adrift in the middle of the space
    let cx = slot.cx, cy = slot.cy;
    if (slot.name === "left") cx = slot.x1 - px / 2;
    if (slot.name === "right") cx = slot.x0 + px / 2;
    if (slot.name === "above") cy = slot.y1 - px / 2;
    if (slot.name === "below") cy = slot.y0 + px / 2;
    const perUnit = placeAtPixel(group, cam, W, H, cx, cy, dist);
    group.scale.setScalar((px / perUnit / (2 * R)) * grow);
    group.position.y += rise * group.scale.x * 2 * R;
    return { ...slot, cx, cy, px };
  }
  return { group, update, place };
}

// A stage layer that must never cut through a prop (CO-10): floors, ground glows, haze sheets. Its depth goes to the far
// plane, which keeps it a pure backdrop: a blended floor that keeps its true depth paints over any part of a prop that
// dips below its plane (a phone's low corner as it rolls for a tap). `scenery` declares the only spans, [from, to] in
// film seconds, where scenery stands on the layer and must meet it: call the returned switch's `at(t)` in render(t)
// and the layer keeps its own depth inside those spans and is a backdrop everywhere else. QA reads the mark and fails
// a floor that has its own depth outside a declared span, or a span that holds a tap or a key moment.
export function backdropDepth(material, scenery = []) {
  const back = { value: 1, scenery, at(t) { this.value = scenery.some(([a, b]) => t >= a && t <= b) ? 0 : 1; } };
  material.depthWrite = false;
  material.userData.pvBackdrop = back;
  material.onBeforeCompile = (shader) => {
    shader.uniforms.uPvBack = back;
    shader.vertexShader = "uniform float uPvBack;\n"
      + shader.vertexShader.replace(/\}\s*$/, "  gl_Position.z = mix(gl_Position.z, gl_Position.w * 0.99999, uPvBack);\n}");
  };
  material.needsUpdate = true;
  return back;
}

// A named brand graphic (the demo's own art, e.g. a feature's icon), staged as approved (PT-6, PT-8): shown from just
// after the tap, about 300 px wide at 1920 (a plane 1.0 units wide with the starter camera; 1.06 on one approved film), self-lit
// at 0.92 with no glow plate, scaling 0 to 1 over 0.75 s with ob and settling its yaw from -2.4 to 0.06 rad over about
// 3 s with o. The texture must be the staged file itself (qa-plan required_assets checks its hash), never a redraw.
//   const icon = placeBrandIcon(scene, T.featureIcon, { aspect: 1150 / 1960, at: [-0.015, 0.2, 0.12] });
//   ... in render(t): icon.update(t, T5);   // T5: the tap
export function placeBrandIcon(scene, texture, { width = 1.0, aspect = 1, at = [0, 0, 0], delay = 0.95, settle = 3.0 } = {}) {
  const group = new THREE.Group();
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, width * aspect), new THREE.MeshBasicMaterial({
    map: texture, transparent: true, depthWrite: false, side: THREE.DoubleSide, color: new THREE.Color(0.92, 0.92, 0.92),
  }));
  mesh.renderOrder = 40;
  group.add(mesh);
  group.visible = false;
  scene.add(group);
  function update(t, tap) {
    const t0 = tap + delay;
    group.visible = t > t0;
    if (!group.visible) return;
    const es = K(t, [[t0, 0], [t0 + 0.75, 1, "ob"]]);
    group.position.set(at[0], at[1], at[2]);
    group.rotation.set(0, K(t, [[t0, -2.4], [t0 + settle, 0.06, "o"]]), 0);
    group.scale.setScalar(Math.max(es, 0.0001));
  }
  return { group, mesh, update };
}

// A rounded rectangle w x h (corner r) with its UVs running 0..1 across it: the phone's screen.
export function screenGeometry(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2;
  s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.absarc(x + w - r, y + r, r, -PI / 2, 0, false);
  s.lineTo(x + w, y + h - r); s.absarc(x + w - r, y + h - r, r, 0, PI / 2, false);
  s.lineTo(x + r, y + h); s.absarc(x + r, y + h - r, r, PI / 2, PI, false);
  s.lineTo(x, y + r); s.absarc(x + r, y + r, r, PI, 1.5 * PI, false);
  const g = new THREE.ShapeGeometry(s, 20), p = g.attributes.position, uv = g.attributes.uv;
  for (let i = 0; i < p.count; i++) uv.setXY(i, 0.5 + p.getX(i) / w, 0.5 + p.getY(i) / h);
  return g;
}

// The neutral home screen on the phone until the first tap (PS-3), built in code: status bar, wallpaper, page dots,
// a dock, and simple glyphs on plain rounded-square icons. It carries no genuine OS or brand mark and copies no
// particular OS: never swap in a store, vendor or system icon.
export function makeGenericHome(maxAniso = 8) {
  const CW = 780, CH = 1688, cv = document.createElement("canvas"); cv.width = CW; cv.height = CH;
  const g = cv.getContext("2d"), WH = "#ffffff", white = (alpha) => `rgba(255,255,255,${alpha})`;
  const wp = g.createLinearGradient(0, 0, CW * 0.35, CH);
  wp.addColorStop(0, "#27456b"); wp.addColorStop(0.45, "#3d5f86"); wp.addColorStop(0.78, "#8a7a8f"); wp.addColorStop(1, "#d59a78");
  g.fillStyle = wp; g.fillRect(0, 0, CW, CH);
  const glow = g.createRadialGradient(CW * 0.72, CH * 0.8, 0, CW * 0.72, CH * 0.8, CW * 0.9);
  glow.addColorStop(0, "rgba(255,214,170,0.45)"); glow.addColorStop(1, "rgba(255,214,170,0)");
  g.fillStyle = glow; g.fillRect(0, 0, CW, CH);
  const rr = (x, y, w, h, r) => { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); };
  g.fillStyle = WH; g.font = "600 34px Helvetica, Arial, sans-serif"; g.textBaseline = "middle"; g.textAlign = "left";
  g.fillText("10:08", 64, 64);
  for (let i = 0; i < 4; i++) g.fillRect(CW - 208 + i * 13, 76 - (i + 1) * 7, 9, (i + 1) * 7);
  g.lineWidth = 3; g.strokeStyle = WH; rr(CW - 132, 49, 58, 28, 8); g.stroke(); rr(CW - 126, 55, 40, 16, 4); g.fill(); g.fillRect(CW - 71, 58, 5, 10);
  const S = 132, GAPX = (CW - 4 * S) / 5, X = (c) => GAPX + c * (S + GAPX), Y0 = 196, ROWH = 214;
  const dot = (x, y, r) => { g.beginPath(); g.arc(x, y, r, 0, 7); g.fill(); };
  const glyph = {
    camera(x, y, c) { g.fillStyle = WH; rr(x + 28, y + 48, 76, 52, 10); g.fill(); rr(x + 50, y + 36, 32, 18, 6); g.fill(); g.fillStyle = c; dot(x + 66, y + 74, 17); g.fillStyle = WH; dot(x + 66, y + 74, 9); },
    chat(x, y) { g.fillStyle = WH; rr(x + 28, y + 34, 76, 54, 20); g.fill(); g.beginPath(); g.moveTo(x + 44, y + 80); g.lineTo(x + 40, y + 104); g.lineTo(x + 66, y + 86); g.closePath(); g.fill(); },
    clock(x, y, c) { g.fillStyle = WH; dot(x + 66, y + 66, 38); g.strokeStyle = c; g.lineWidth = 6; g.lineCap = "round"; g.beginPath(); g.moveTo(x + 66, y + 42); g.lineTo(x + 66, y + 66); g.lineTo(x + 84, y + 76); g.stroke(); },
    mail(x, y, c) { g.fillStyle = WH; rr(x + 26, y + 40, 80, 54, 8); g.fill(); g.strokeStyle = c; g.lineWidth = 6; g.lineJoin = "round"; g.beginPath(); g.moveTo(x + 30, y + 46); g.lineTo(x + 66, y + 72); g.lineTo(x + 102, y + 46); g.stroke(); },
    pin(x, y, c) { g.fillStyle = WH; g.beginPath(); g.arc(x + 66, y + 56, 26, Math.PI, 0); g.quadraticCurveTo(x + 92, y + 78, x + 66, y + 106); g.quadraticCurveTo(x + 40, y + 78, x + 40, y + 56); g.fill(); g.fillStyle = c; dot(x + 66, y + 56, 10); },
    calendar(x, y, c) { g.fillStyle = WH; rr(x + 28, y + 34, 76, 70, 10); g.fill(); g.fillStyle = c; g.fillRect(x + 28, y + 52, 76, 6); for (let r = 0; r < 2; r++) for (let k = 0; k < 3; k++) g.fillRect(x + 42 + k * 20, y + 68 + r * 16, 9, 9); },
    sun(x, y) { g.fillStyle = WH; dot(x + 66, y + 66, 20); g.strokeStyle = WH; g.lineWidth = 7; g.lineCap = "round"; for (let i = 0; i < 8; i++) { const a = (i * Math.PI) / 4; g.beginPath(); g.moveTo(x + 66 + Math.cos(a) * 31, y + 66 + Math.sin(a) * 31); g.lineTo(x + 66 + Math.cos(a) * 41, y + 66 + Math.sin(a) * 41); g.stroke(); } },
    lines(x, y, c) { g.fillStyle = WH; rr(x + 32, y + 28, 68, 78, 8); g.fill(); g.fillStyle = c; for (let i = 0; i < 4; i++) g.fillRect(x + 44, y + 46 + i * 14, i === 3 ? 28 : 44, 5); },
    photo(x, y, c) { g.fillStyle = WH; rr(x + 26, y + 36, 80, 62, 8); g.fill(); g.fillStyle = c; g.beginPath(); g.moveTo(x + 32, y + 92); g.lineTo(x + 56, y + 62); g.lineTo(x + 72, y + 80); g.lineTo(x + 84, y + 68); g.lineTo(x + 100, y + 92); g.closePath(); g.fill(); dot(x + 88, y + 52, 7); },
    gear(x, y, c) { g.strokeStyle = WH; g.lineWidth = 12; g.lineCap = "butt"; for (let i = 0; i < 8; i++) { const a = (i * Math.PI) / 4; g.beginPath(); g.moveTo(x + 66 + Math.cos(a) * 26, y + 66 + Math.sin(a) * 26); g.lineTo(x + 66 + Math.cos(a) * 40, y + 66 + Math.sin(a) * 40); g.stroke(); } g.fillStyle = WH; dot(x + 66, y + 66, 30); g.fillStyle = c; dot(x + 66, y + 66, 12); },
    grid(x, y) { g.fillStyle = WH; for (let r = 0; r < 3; r++) for (let k = 0; k < 3; k++) { rr(x + 34 + k * 23, y + 34 + r * 23, 17, 17, 4); g.fill(); } },
    play(x, y) { g.fillStyle = WH; g.beginPath(); g.moveTo(x + 50, y + 38); g.lineTo(x + 96, y + 66); g.lineTo(x + 50, y + 94); g.closePath(); g.fill(); },
    globe(x, y) { g.strokeStyle = WH; g.lineWidth = 6; g.beginPath(); g.arc(x + 66, y + 66, 36, 0, 7); g.stroke(); g.beginPath(); g.ellipse(x + 66, y + 66, 15, 36, 0, 0, 7); g.stroke(); g.beginPath(); g.moveTo(x + 30, y + 66); g.lineTo(x + 102, y + 66); g.stroke(); },
    heart(x, y) { g.fillStyle = WH; g.beginPath(); g.moveTo(x + 66, y + 100); g.bezierCurveTo(x + 16, y + 66, x + 36, y + 22, x + 66, y + 50); g.bezierCurveTo(x + 96, y + 22, x + 116, y + 66, x + 66, y + 100); g.fill(); },
    note(x, y) { g.fillStyle = WH; g.beginPath(); g.ellipse(x + 50, y + 92, 15, 11, -0.3, 0, 7); g.fill(); g.beginPath(); g.ellipse(x + 90, y + 82, 15, 11, -0.3, 0, 7); g.fill(); g.fillRect(x + 58, y + 38, 7, 54); g.fillRect(x + 98, y + 28, 7, 54); g.beginPath(); g.moveTo(x + 58, y + 38); g.lineTo(x + 105, y + 28); g.lineTo(x + 105, y + 42); g.lineTo(x + 58, y + 52); g.closePath(); g.fill(); },
    handset(x, y) { g.strokeStyle = WH; g.lineWidth = 15; g.lineCap = "round"; g.beginPath(); g.arc(x + 82, y + 50, 46, Math.PI * 0.56, Math.PI * 0.94); g.stroke(); g.lineWidth = 24; g.beginPath(); g.arc(x + 82, y + 50, 46, Math.PI * 0.5, Math.PI * 0.58); g.stroke(); g.beginPath(); g.arc(x + 82, y + 50, 46, Math.PI * 0.92, Math.PI); g.stroke(); },
  };
  const icon = (x, y, c, name) => {
    g.save(); g.shadowColor = "rgba(0,0,0,0.25)"; g.shadowBlur = 18; g.shadowOffsetY = 6; g.fillStyle = c; rr(x, y, S, S, 32); g.fill(); g.restore();
    const hi = g.createLinearGradient(0, y, 0, y + S); hi.addColorStop(0, white(0.2)); hi.addColorStop(1, white(0)); g.fillStyle = hi; rr(x, y, S, S, 32); g.fill();
    glyph[name](x, y, c);
  };
  [[["#5b6b7d", "camera"], ["#3f8f8a", "chat"], ["#2c3440", "clock"], ["#4d74b8", "mail"]],
    [["#b0567a", "note"], ["#4f9a63", "pin"], ["#c66a4a", "calendar"], ["#d9a03c", "sun"]],
    [["#8a6fb5", "lines"], ["#3d8fb0", "photo"], ["#6c7684", "gear"], ["#b3506a", "heart"]],
    [["#566fa8", "globe"], ["#a8643f", "play"], ["#4a8a80", "grid"], ["#7d8a4c", "lines"]],
  ].forEach((row, r) => row.forEach(([c, n], k) => icon(X(k), Y0 + r * ROWH, c, n)));
  for (let i = 0; i < 3; i++) { g.fillStyle = white(i === 0 ? 0.95 : 0.4); dot(CW / 2 - 26 + i * 26, 1378, 7); }
  g.fillStyle = white(0.22); rr(26, 1440, CW - 52, 196, 56); g.fill();
  [["#4f9a63", "handset"], ["#4d74b8", "globe"], ["#3f8f8a", "chat"], ["#b0567a", "note"]].forEach(([c, n], k) => icon(X(k), 1472, c, n));
  g.fillStyle = white(0.85); rr(CW / 2 - 130, CH - 28, 260, 9, 4.5); g.fill();
  const tx = new THREE.CanvasTexture(cv);
  tx.colorSpace = THREE.SRGBColorSpace; tx.anisotropy = maxAniso; tx.needsUpdate = true;
  return tx;
}

// The one phone's screen (PT-5), shared by every film:
// - until the first tap, the neutral home screen is what it shows; that tap makes the app expand from where the finger touched
//   (an opaque round-cornered window filling the screen in 0.45 s) onto Home, the first `nav` row (PS-3, PS-2). There
//   is no install or app-store step, since no app is needed;
// - it stays fully bright from the first frame it appears in to the last (PS-4): nothing here sleeps, wakes or dims it,
//   and films may not lay any grey, hazy or dimming layer over it;
// - a screen change is an opaque 0.4 s io slide, never a cross-fade (MO-6).
//   const screen = makePhoneScreen({ width: 0.99 });  phone.add(screen.mesh);  screen.mesh.position.z = depth / 2 + 0.002;
//   ... in render(t): screen.update(t, FIRST_TAP, [[0, T.home], [W_ALBUM, T.album], ...]);   // [from second, texture]
// scripts/qa/trace.mjs samples its uOpen through the film, and run_qa.py checks it against qa-plan taps[0].
export function makePhoneScreen({ width = 0.99, height = (width * 2532) / 1170, radius = 0.135, home = null, tapAt = [0.5, 0.955] } = {}) {
  const U = { tA: { value: null }, tB: { value: null }, tH: { value: home || makeGenericHome() }, uSlide: { value: 0 }, uOpen: { value: 0 },
    uAspect: { value: width / height }, uTap: { value: new THREE.Vector2(tapAt[0], tapAt[1]) } };
  const mesh = new THREE.Mesh(screenGeometry(width, height, radius), new THREE.ShaderMaterial({
    uniforms: U, vertexShader: VS,
    fragmentShader: `
      varying vec2 vUv; uniform sampler2D tA, tB, tH; uniform float uSlide, uOpen, uAspect; uniform vec2 uTap;
      void main(){
        if (uOpen < 1.0) {
          vec3 h = texture2D(tH, vUv).rgb;
          vec2 ctr = mix(uTap, vec2(0.5), uOpen);
          vec2 hf = mix(vec2(0.07, 0.07 * uAspect), vec2(0.5), uOpen);
          vec2 pp = abs(vUv - ctr) * vec2(uAspect, 1.0), bb = hf * vec2(uAspect, 1.0);
          float rad = min(bb.x, bb.y) * mix(0.45, 0.3, uOpen);
          float sd = length(max(pp - bb + rad, 0.0)) - rad;
          float inside = smoothstep(0.003, -0.003, sd) * smoothstep(0.0, 0.12, uOpen);
          vec3 a = texture2D(tA, clamp((vUv - ctr) / hf * 0.5 + 0.5, 0.0, 1.0)).rgb;
          gl_FragColor = vec4(mix(h, a, inside) * 0.9, 1.0);
          return;
        }
        float x = vUv.x + uSlide;
        vec3 c = x <= 1.0 ? texture2D(tA, vec2(clamp(x, 0.0, 1.0), vUv.y)).rgb : texture2D(tB, vec2(clamp(x - 1.0, 0.0, 1.0), vUv.y)).rgb;
        float seam = x - 1.0;
        c *= 1.0 - 0.3 * smoothstep(0.0, -0.06, seam) * smoothstep(-0.12, -0.02, seam) * step(0.001, uSlide);
        gl_FragColor = vec4(c * 0.9, 1.0);
      }`,
  }));
  mesh.name = "pv-phone-screen";
  mesh.userData.pv = "phone-screen";
  function update(t, firstTap, nav) {
    let i = 0;
    while (i + 1 < nav.length && t >= nav[i + 1][0]) i++;
    const k = i > 0 ? clamp((t - nav[i][0]) / 0.4) : 1;
    U.tA.value = k < 1 ? nav[i - 1][1] : nav[i][1];
    U.tB.value = nav[i][1];
    U.uSlide.value = k < 1 ? E.io(k) : 0;
    U.uOpen.value = firstTap == null ? 1 : K(t, [[firstTap + 0.02, 0], [firstTap + 0.47, 1, "o"]]);
  }
  return { mesh, uniforms: U, update };
}

export function mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export async function loadImage(url) {
  const img = new Image();
  img.src = url;
  await img.decode();
  return img;
}

export async function loadTextures(renderer, map) {
  const names = Object.keys(map);
  const imgs = await Promise.all(names.map((n) => loadImage(map[n])));
  const maxAniso = Math.min(8, renderer.capabilities.getMaxAnisotropy());
  const T = {};
  names.forEach((n, i) => {
    const tx = new THREE.Texture(imgs[i]);
    tx.colorSpace = THREE.SRGBColorSpace;
    tx.anisotropy = maxAniso;
    tx.needsUpdate = true;
    T[n] = tx;
  });
  return T;
}

// The renderer both films used: no alpha, preserved buffer, neutral tone mapping, pixel ratio 1.
export function makeRenderer(canvas, W, H) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, preserveDrawingBuffer: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(1);
  renderer.setSize(W, H, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.toneMappingExposure = 1.0;
  return renderer;
}

const VS = "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }";

// The end card (EL-1 through EL-4): the brand pack's logo resolves out of light in the `glow` colour with its own glow,
// a reveal ring in that colour and one light sweep, rays shading from `rays[0]` at the centre to `rays[1]` at the
// edge, sitting halfway between the caption top and the frame's upper edge, and holds. No client branding and no call to action.
// Themed stage effects (coloured rays, beams) have to be gone 0.3 s past the logo cut (EL-4); the caller does that
// with the returned `stageFade`. The film passes the pack's params (pack.json end_card.kit); the defaults here are
// the values every film made before the params existed was built with, so such a film plays unchanged.
// Its own animation runs END_CARD_ANIM_S. The film ends END_CARD_HOLD_S past the logo cut, leaving room for the
// complete end-card stinger (MU-5): once its own animation is over the logo just stays, the slow push settling as the
// film finishes and the rays still turning, without any fade or added effect. An end card within 0.25 s of its own length (a film made
// before the stinger) plays to the film's end exactly as it did.
//   const end = makeEndCard(scene, T.logo);  ...  in render(t): const fx = end.update(t, cutLogo, DUR, cam);
//   logoY: 0.11 world units with the starter camera (fov 32, travelling z 5.9 -> 5.3, aimed at y -0.12) centres it for 1920x1080 with the
//   caption band at y 900; re-measure with qa/visual.py logo for another framing (EL-3).
// With { over: true } (SW-10) the card fades up over the last shot of the film as that shot goes to black beneath it,
// in the same moment, so a partly transparent logo finishes on pure black: no camera of its own (fx.camera is null, the shot keeps
// its camera), a black veil over all of the shot, starting at the logo cut and lasting END_CARD_BLACK_S (fx.stageFade 1
// to 0, for the film's own backdrop and dust; fx.effectsFade is the EL-4 ramp for themed beams and coloured rays),
// and the logo, rays and ring drawn over the veil where, and as large as, the end card's own camera would place them,
// whatever the shot's camera does. Call update once the shot has posed its camera. Without it the card plays with its
// own camera.
export const END_CARD_ANIM_S = 4.2, END_CARD_HOLD_S = 6.95, END_CARD_BLACK_S = 0.55;
export function makeEndCard(scene, logoTexture, { logoY = 0.11, size = 3.15, ring = true, over = false,
  glow = [1.0, 0.72, 0.3], rays: rayColours = [[1.0, 0.86, 0.55], [0.95, 0.55, 0.16]] } = {}) {
  const logoU = { map: { value: logoTexture }, uOpacity: { value: 0 }, uBias: { value: 0 }, uSweep: { value: -1 }, uBoost: { value: 1 } };
  const logo = new THREE.Mesh(new THREE.PlaneGeometry(size, size), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, uniforms: logoU, vertexShader: VS,
    fragmentShader: `
      varying vec2 vUv; uniform sampler2D map; uniform float uOpacity, uBias, uSweep, uBoost;
      void main(){
        vec4 c = texture2D(map, vUv, uBias);
        float lum = dot(c.rgb, vec3(0.3, 0.6, 0.1));
        float band = smoothstep(0.14, 0.0, abs(vUv.x * 0.7 + vUv.y * 0.5 - uSweep));
        vec3 col = c.rgb * uBoost + c.rgb * band * 2.2 * smoothstep(0.05, 0.5, lum);
        gl_FragColor = vec4(col, c.a * uOpacity);
      }`,
  }));
  logo.visible = false;
  scene.add(logo);
  const raysU = { uK: { value: 0 }, uTime: { value: 0 }, uIn: { value: new THREE.Vector3(...rayColours[0]) },
    uOut: { value: new THREE.Vector3(...rayColours[1]) } };
  const rays = new THREE.Mesh(new THREE.PlaneGeometry(11, 11), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: raysU, vertexShader: VS,
    fragmentShader: `
      varying vec2 vUv; uniform float uK, uTime; uniform vec3 uIn, uOut;
      void main(){
        vec2 p = vUv - 0.5; float r = length(p) * 2.0; float a = atan(p.y, p.x);
        float ry = pow((0.5 + 0.5 * sin(a * 14.0 + uTime * 0.25)) * (0.5 + 0.5 * sin(a * 5.0 - uTime * 0.17 + 1.0)), 2.2);
        float f = exp(-r * 4.2) * (0.55 + 0.75 * ry) + exp(-r * 10.0) * 0.5;
        gl_FragColor = vec4(mix(uIn, uOut, smoothstep(0.1, 0.9, r)) * f * uK, 1.0);
      }`,
  }));
  rays.visible = false;
  rays.position.z = -0.6;
  scene.add(rays);
  const GLOW = new THREE.Color(...glow);
  const ringMesh = new THREE.Mesh(new THREE.RingGeometry(0.972, 1.0, 128), new THREE.MeshBasicMaterial({
    color: GLOW.clone(), transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, depthTest: false, side: THREE.DoubleSide,
  }));
  ringMesh.renderOrder = 60;
  ringMesh.visible = false;
  scene.add(ringMesh);
  // full-screen black in clip space, drawn after the whole shot and under the card
  const veilU = { uK: { value: 0 } };
  const veil = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, depthTest: false, uniforms: veilU,
    vertexShader: "void main(){ gl_Position = vec4(position.xy, 0.0, 1.0); }",
    fragmentShader: "uniform float uK; void main(){ gl_FragColor = vec4(0.0, 0.0, 0.0, uK); }",
  }));
  veil.frustumCulled = false;
  veil.renderOrder = 69;
  veil.visible = false;
  if (over) scene.add(veil);
  if (over) {
    rays.material.depthTest = logo.material.depthTest = false;
    rays.renderOrder = 70;
    logo.renderOrder = 71;
    ringMesh.renderOrder = 72;
  }
  // window.__ENDCARD (qa/visual.py endcard, EL-3): only the card renders, on black, so the bright item held under it
  // (SW-10) is never measured as the logo. Applied just before each render, after whatever the film set
  if (typeof window !== "undefined" && window.__ENDCARD) {
    const card = new Set([logo, rays, ringMesh]);
    scene.onBeforeRender = () => {
      scene.background = null;
      for (const o of scene.children) if (!card.has(o)) o.visible = false;
      if (typeof document === "undefined") return;
      for (const id of ["overlay", "stage-fill"]) {
        const el = document.getElementById(id);
        if (el) el.style.visibility = "hidden";
      }
    };
  }
  // the end card's own camera, kept only to carry its framing onto the shot's camera when `over`
  const approved = new THREE.PerspectiveCamera(), at = new THREE.Vector3(), turn = new THREE.Quaternion();
  function carry(obj, cam) {
    at.copy(obj.position);
    approved.worldToLocal(at);
    obj.position.copy(cam.localToWorld(at));
    obj.quaternion.premultiply(turn);
  }

  function update(t, c, DUR, cam) {
    const on = t >= c;
    logo.visible = rays.visible = on;
    ringMesh.visible = false;
    veil.visible = over && on;
    if (!on) veilU.uK.value = 0;
    if (!on) return { stageFade: 1, active: false };
    logo.position.set(0, logoY, 0);
    logo.rotation.set(0, 0, 0);
    const e = DUR - c > END_CARD_ANIM_S + 0.25 ? c + END_CARD_ANIM_S : DUR;
    const x = Math.max(0, t - e), held = x - (x * x) / (2 * Math.max(DUR - e, 1e-3));
    logo.scale.setScalar(K(t, [[c, 1.3], [c + 0.5, 1.0, "o5"], [e, 1.035, "lin"]]) + (0.035 / (END_CARD_ANIM_S - 0.5)) * held);
    logoU.uOpacity.value = K(t, [[c + 0.22, 0], [c + 0.55, 1, "o"]]);
    logoU.uBias.value = K(t, [[c + 0.22, 5], [c + 0.6, 0, "o"]]);
    logoU.uSweep.value = K(t, [[c + 0.7, -0.25], [c + 2.0, 1.5, "ios"]]);
    logoU.uBoost.value = K(t, [[c + 0.02, 2.0], [c + 0.8, 1.05, "o"]]);
    rays.position.set(0, logoY, -0.6);
    raysU.uK.value = K(t, [[c, 0], [c + 0.15, 0.5], [c + 1.6, 0.2, "o"], [e, 0.16, "lin"]]);
    raysU.uTime.value = t;
    const u = (t - (c + 0.3)) / 1.3;
    const camZ = K(t, [[c, 5.9], [e, 5.3, "lin"]]) - (0.6 / END_CARD_ANIM_S) * held;
    if (over) {
      approved.position.set(0, 0, camZ);
      approved.lookAt(0, -0.12, 0);
      approved.updateMatrixWorld();
      cam.updateMatrixWorld();
    }
    if (ring && u > 0 && u < 1) {
      ringMesh.visible = true;
      ringMesh.position.set(0, logoY, 0.05);
      ringMesh.quaternion.copy(over ? approved.quaternion : cam.quaternion);
      ringMesh.scale.setScalar(lerp(0.4, 1.9, E.o(u)));
      ringMesh.material.opacity = 1;
      ringMesh.material.color.copy(GLOW).multiplyScalar(0.8 * Math.pow(1 - u, 1.6));
    }
    const bloom = K(t, [[c, 0.8], [c + 1.5, 0.42, "o"]]), effectsFade = K(t, [[c, 0.45], [c + 0.3, 0, "o"]]);
    if (over) {
      turn.copy(cam.quaternion).multiply(approved.quaternion.clone().invert());
      rays.quaternion.identity();
      for (const obj of ringMesh.visible ? [logo, rays, ringMesh] : [logo, rays]) carry(obj, cam);
      veilU.uK.value = K(t, [[c, 0], [c + END_CARD_BLACK_S, 1, "o"]]);
      return { active: true, camera: null, bloom, stageFade: 1 - veilU.uK.value, effectsFade };
    }
    return {
      active: true,
      camera: { pos: [0, 0, camZ], look: [0, -0.12, 0] },
      bloom,
      stageFade: effectsFade,
      effectsFade,
    };
  }
  return { logo, rays, veil, update };
}

// Wire a film into the HyperFrames page: build() must return render(t). index.html creates
// window.__film and resolves window.__hf.buildReady.film through it.
export function mountFilm(build) {
  build().then((render) => {
    window.__film.render = render;
    render(window.__film.time || 0);
    window.__film.resolve();
  }).catch((err) => {
    console.error("film build failed", err);
    window.__film.resolve();
  });
}
