// Starter film written by promo-video new_film.py (in scripts/film/). The builder replaces the
// shot functions with this promo's beats (SKILL.md Step 5); keep the structure: a single three.js
// world inside one WebGL canvas, every value a pure function of t, the brand pack's end card from the
// stage kit on the last cut. Read hyperframes-core and hyperframes-animation live before editing.
/* global window, document */
import * as THREE from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { TIMING } from "./timing.js";
import { K, clamp, mulberry32, makeRenderer, loadTextures, makeEndCard, backdropDepth, mountFilm, tapTimes, touchProp } from "./stage-kit.js";

const W = Number("__W__"), H = Number("__H__"), DUR = TIMING.DUR, C = TIMING.cuts, LOGO_CUT = C[C.length - 2];
const TAPS = tapTimes(TIMING); // the declared touches (plan.json "taps"); each already has its sound in the bed (MU-10)
const GROUND = new THREE.Color("__GROUND__"), ACCENT = new THREE.Color("__ACCENT__");
const END_CARD = __END_CARD__; // the brand pack's end-card params (pack.json end_card.kit)

async function build() {
  const renderer = makeRenderer(document.getElementById("gl"), W, H);
  const T = await loadTextures(renderer, { logo: "assets/tex/__LOGO__" });
  const scene = new THREE.Scene();
  const cam = new THREE.PerspectiveCamera(W > H ? 32 : 52, W / H, 0.1, 100);
  // the motion trace (trace.mjs, in scripts/qa/) samples this scene and camera; QA fails a film that does not expose them
  window.__pvScene = scene;
  window.__pvCamera = cam;

  // a stage with light and depth (CL-1): graded backdrop in the client's ground colour, soft accent glow, drifting dust
  const bgU = { uGround: { value: GROUND }, uAccent: { value: ACCENT }, uT: { value: 0 }, uFade: { value: 1 } };
  const backdrop = new THREE.Mesh(new THREE.PlaneGeometry(40, 24), new THREE.ShaderMaterial({
    uniforms: bgU, depthWrite: false,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `varying vec2 vUv; uniform vec3 uGround, uAccent; uniform float uT, uFade;
      void main(){ vec2 p = vUv - vec2(0.5, 0.56); float r = length(p * vec2(1.0, 1.6));
        vec3 c = uGround * mix(1.25, 0.18, smoothstep(0.0, 0.75, r)) + uAccent * 0.06 * exp(-r * 6.0) * (0.9 + 0.1 * sin(uT * 0.4));
        gl_FragColor = vec4(c * uFade, 1.0); }`,
  }));
  backdrop.position.z = -6;
  // every stage layer (this backdrop, floors, ground glows, haze sheets) is placed with backdropDepth: it is drawn at
  // the far plane, so it can never cut a prop that dips below or behind it (CO-10)
  backdropDepth(backdrop.material);
  scene.add(backdrop);
  const rnd = mulberry32(7), N = 700, pos = new Float32Array(N * 3);
  for (let i = 0; i < N; i++) { pos[i * 3] = (rnd() - 0.5) * 14; pos[i * 3 + 1] = (rnd() - 0.5) * 8; pos[i * 3 + 2] = -rnd() * 5; }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  const dust = new THREE.Points(dustGeo, new THREE.PointsMaterial({ color: ACCENT, size: 0.018, transparent: true, opacity: 0.55, depthWrite: false }));
  scene.add(dust);

  // the prop that touches (the phone): build it inside this group, in place of the stand-in slab. The kit places the
  // group for every declared tap, and the trace counts a touch only for a group that holds a visible mesh
  const toucher = new THREE.Group();
  toucher.name = "toucher";
  toucher.add(new THREE.Mesh(new THREE.BoxGeometry(0.5, 1.08, 0.04), new THREE.MeshBasicMaterial({ color: 0x15171c })));
  scene.add(toucher);

  // SW-10: the final shot is just the front of the item, centred; it reaches full size on the name line's first word
  // (TIMING.words) and holds with its float for 1.0 s once the line is over; when the logo cut comes, the end card fades up as
  // the kit's veil fades the shot to black under it, so the logo ends on pure black
  const end = makeEndCard(scene, T.logo, { ...END_CARD, over: true });

  const composer = new EffectComposer(renderer, new THREE.WebGLRenderTarget(W, H, { type: THREE.HalfFloatType, samples: 4 }));
  composer.setPixelRatio(1);
  composer.setSize(W, H);
  composer.addPass(new RenderPass(scene, cam));
  const bloom = new UnrealBloomPass(new THREE.Vector2(W, H), 0.42, 0.7, 1.1);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  function render(t) {
    t = clamp(t, 0, DUR);
    bgU.uT.value = t;
    dust.position.y = (t * 0.02) % 1;
    // replace with this promo's shots; each shot stays in motion from start to finish (MO-5), the last one to the film's
    // end under the end card. The phone's screen comes
    // from makePhoneScreen in the stage kit (a generic home screen until the first tap, then the app opens on Home, at full
    // brightness throughout: PS-3, PS-4); phone and item both carry gentleFloat in every shot (MO-7). Every
    // touch is the kit's touchProp moving the toucher from its rest place to the touch place on each declared tap, so
    // the picture touches where its sound hits (MU-10; the trace measures it, tap-touches). Set the two places per shot
    touchProp(toucher, t, TAPS, [0.9, 0.25, 0.6], [0, 0, 0.1]);
    cam.position.set(K(t, [[0, 0.3], [LOGO_CUT, -0.3, "lin"]]), 0, 5.9);
    cam.lookAt(0, -0.12, 0);
    bloom.strength = 0.42;
    const fx = end.update(t, LOGO_CUT, DUR, cam);
    if (fx.active) {
      if (fx.camera) {
        cam.position.set(...fx.camera.pos);
        cam.lookAt(...fx.camera.look);
      }
      bloom.strength = fx.bloom;
    }
    dust.material.opacity = 0.55 * fx.stageFade;
    // with { over: true } stageFade goes 1 to 0 with the kit's black veil as the card fades in (SW-10); themed beams and
    // coloured rays fade with fx.effectsFade (EL-4)
    bgU.uFade.value = 0.3 + 0.7 * fx.stageFade;
    if (window.__MASK) {
      // layout QA (qa/visual.py mask): props and overlay text on black, no atmosphere
      backdrop.visible = false; dust.visible = false; end.rays.visible = false; bloom.strength = 0;
      const scrim = document.getElementById("scrim"); if (scrim) scrim.style.opacity = "0";
    }
    cam.updateMatrixWorld();
    composer.render();
  }

  await renderer.compileAsync(scene, cam);
  for (let i = 12; i >= 0; i--) render((DUR * i) / 12);
  return render;
}

mountFilm(build);
