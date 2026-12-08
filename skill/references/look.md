# The look: client colours and two QA hooks

Every film's look has two halves: a fixed half from the brand pack, identical across that brand's films (the look document `pack.json` `look.spec` names), and a client half taken from the product's theme (CL-2 in the house taste). This file is the base's part: how the client half is resolved, and the two QA hooks every film honours.

## Client half (one per film, from the product's theme)

`promo.py settings` works it out from the export's `look.json` (a brand pack's source adapter maps the demo's theme to these roles) and writes it to `settings.json` `look.client`, naming the theme key behind each value:

| Role | Rule | Used for |
|---|---|---|
| `ground` | the darkest colour in the theme | tint of the stage behind the props (deepened toward black by the backdrop shader) |
| `accent` | a theme colour legible against a dark stage, never a state colour or a call-to-action colour (the pack's source adapter decides which theme colours it tries, and in what order) | labels, rules, the active caption word, light accents |
| `ink` | a light theme colour, else the lightest one | caption text, titles |
| `face` | the theme's display font, as a type family the film can load | one display face for labels, the title and captions (TC-3) |

When the theme sets no face, the brief picks it from the client's own material (deck, art, brand guide) and records the source (CL-2). The brief also names the atmosphere and cites where it came from. A client's logo lettering appears only inside the client's own art and screens, never set as film type (TC-3). Readability (BR-1, TC-2) beats atmosphere.

## Layout QA hook

Every film honours `window.__MASK`: when it is set, hide the backdrop, haze, beams, glow, rays, bloom and the scrim so only props and overlay text render on black. `scripts/qa/visual.py` sets it on a throwaway copy to measure group balance (CO-1) on clean frames. The starter film already does this; keep it working when adding atmosphere.

`window.__ENDCARD` is the end-card counterpart, which the stage kit's `makeEndCard` honours for every film automatically: just before each render it hides every scene object but the card's logo, rays and ring, the scene background, `#overlay` and `#stage-fill`. `run_qa.py` measures EL-3 on these frames (`visual.endcard`), because the film's last shot holds under the card (SW-10) and a bright item there would be measured as the logo. Keep the card's meshes direct children of the scene, as `makeEndCard` adds them.
