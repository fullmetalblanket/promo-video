#!/usr/bin/env python3
"""Gate a motion trace (trace.mjs) on the house-taste motion numbers (MO-6). numpy.

Usage: python3 scripts/pyrun.py numpy motion_trace.py <trace.json> [--json] [--plan <qa-plan.json>]

Per animated object, over each run of samples where it is visible and not re-placed (a jump of more than TELEPORT_M
units or TELEPORT_RAD radians in one sample, or within 2 samples of a timing.json cut, starts a new run):
  angular velocity    from consecutive world quaternions, yaw included
  SPIN                over any 2 s, the 10th percentile of angular velocity above SPIN_RAD_S: a rotation that keeps
                      going (a turn-over or a settle slows to rest inside 2 s and passes)
  ROTATION            more than ROT_MAX radians turned within any ROT_WINDOW_S
  PEAK                angular velocity (median of 3 samples) above PEAK_RAD_S
  SHAKE               the projected screen position: within any 2 s, at least MIN_TURNS velocity reversals (sustained
                      back-and-forth motion) faster than SHAKE_RAD_S rad/s with an amplitude over SHAKE_PX pixels
  WOBBLE              the same on the rotation (rad) against WOBBLE_RAD
  HARDSTOP            on screen, moving over HARD_FAST units/s (or HARD_FAST_RAD rad/s) for 4 samples and still at
                      half its top speed, then under a tenth of it and still for HOLD_S: a move arriving at full speed
                      into a hold (an eased arrival, an off-screen exit and a one-sample pop are not)
The camera: its world position residual against CAMERA_M at SHAKE_RAD_S (the 0.008 beat kick passes); its yaw, pitch
and roll as a rotation vector against CAMERA_WOBBLE_RAD at SHAKE_RAD_S; its angular velocity against SPIN, PEAK and
ROTATION; and HARDSTOP on its position and rotation, as for an object.
A static object (its own transform never changes; only the camera moves it on screen) gets SHAKE on its screen path and
a screen HARDSTOP with the label limits.
Each `.lbl` label (while opacity > 0.05): SHAKE and HARDSTOP in pixels. Calibrated so the four approved
reference cuts (two films, each horizontal and vertical) pass and the probes in tests/test_motion_trace.py fail.
QA-9: each window the caller passes as `exceptions` (from, to, object: qa-plan motion_exceptions, checked by
timing_checks.exception_windows) exempts that object and what it carries (the trace's `ancestors`; "camera" for the
camera), and nothing else. Its samples are left out of each measure without ending the run: SPIN takes the 10th
percentile of the samples it keeps in a 2 s window and drops a window that keeps under half of them, SHAKE and WOBBLE
count no reversal there and drop such a window too, ROTATION and PEAK add no turn there, and HARDSTOP is not tested
there. So the same motion on either side is still measured. `excepted` reports each exempted object's declared spans
and the spans no 2 s window measures any more because of them (`lost`), and `seconds`, their union over the film,
which timing_checks holds to the cap.
"""
import base64
import json
import math
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("motion_trace.py")

import numpy as np

TELEPORT_M, TELEPORT_RAD = 0.4, 2.0
# ROT_MAX is one full turn: an approved film turns its item 2 pi in about 1.8 s (film.js:640, peak 7.5
# rad/s), so "more than pi per segment" would fail an approved film; 12.6 rad in 1.15 s fails both ROTATION and PEAK.
SPIN_RAD_S, ROT_MAX, ROT_WINDOW_S, PEAK_RAD_S = 0.6, 2 * math.pi + 0.3, 1.5, 12.0
SHAKE_RAD_S, SHAKE_PX, WOBBLE_RAD, CAMERA_M, MIN_TURNS = 8.0, 4.0, 0.03, 0.012, 6
HARD_FAST, HARD_FAST_RAD, HARD_FAST_PX, HOLD_S = 1.0, 1.5, 300.0, 0.3
# the camera's own rotation shake (roll, or a look-at target that shakes): a few thousandths of a radian already moves
# everything on screen by several pixels, so its limit is far below an object's WOBBLE_RAD
CAMERA_WOBBLE_RAD = 0.004


def chrome_path():
    import os
    import shutil
    for c in (os.environ.get("CHROME_BIN"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and os.path.isfile(c):
            return c
    return None


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def rows(b64, width):
    a = np.frombuffer(base64.b64decode(b64), dtype="<f4").astype(np.float64)
    return a.reshape(-1, width)


def quat_angle(qa, qb):
    d = np.abs(np.sum(qa * qb, axis=1)) / (np.linalg.norm(qa, axis=1) * np.linalg.norm(qb, axis=1) + 1e-12)
    return 2 * np.arccos(np.clip(d, -1, 1))


def relative_rotation(q):
    """Each sample's rotation from the first, as a small-angle vector (radians about x, y, z of the first's frame)."""
    q = q / (np.linalg.norm(q, axis=1)[:, None] + 1e-12)
    q = q * np.where(np.sum(q * q[0], axis=1) < 0, -1, 1)[:, None]
    x0, y0, z0, w0 = -q[0, 0], -q[0, 1], -q[0, 2], q[0, 3]  # the first sample's inverse
    x, y, z, w = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    rx = w0 * x + x0 * w + y0 * z - z0 * y
    ry = w0 * y - x0 * z + y0 * w + z0 * x
    rz = w0 * z + x0 * y - y0 * x + z0 * w
    return 2 * np.stack([rx, ry, rz], axis=1)


def runs(ok):
    """[start, end) index ranges where ok is True."""
    out, s = [], None
    for i, v in enumerate(ok):
        if v and s is None:
            s = i
        elif not v and s is not None:
            out.append((s, i))
            s = None
    if s is not None:
        out.append((s, len(ok)))
    return out


def windows(n, size, step):
    return [(i, i + size) for i in range(0, max(1, n - size + 1), step)] if n >= size else []


def oscillation(x, fps, floor, skip=None):
    """Worst 2 s window of sustained back-and-forth motion: (amplitude, rad/s). Velocity reversals (two moving samples,
    more than `floor` per sample, in opposite directions) mark the turning points: a glide, an ease or a settle never
    reverses, a shake reverses every half period. At least MIN_TURNS of them in the window (a shake kept up for the
    window, not a re-pose and a drift that happen to turn twice); amplitude is half the median travel between turning
    points, frequency pi times the reversals per second."""
    v = np.diff(x)
    if skip is not None:
        v = np.where(skip, 0.0, v)
    best = (0.0, 0.0)
    for a, b in windows(len(v), int(2 * fps), max(1, int(fps) // 6)):
        if skip is not None and skip[a:b].sum() > 0.5 * (b - a):
            continue
        idx = [i for i in range(a, b) if abs(v[i]) > floor]
        turns = [j for j, k in zip(idx, idx[1:]) if np.sign(v[j]) != np.sign(v[k])]
        if len(turns) < MIN_TURNS:
            continue
        omega = math.pi * len(turns) / ((b - a) / fps)
        amp = float(np.median(np.abs(np.diff(x[np.array(turns) + 1])))) / 2
        if omega > SHAKE_RAD_S and amp > best[0]:
            best = (amp, omega)
    return best


def abrupt(v, i, fast, fps):
    """Moving for 4 samples, still at least half the move's top speed in the last one, then under a tenth of it: a stop
    at full speed. An eased arrival is already slow in its last sample; a one-sample pop never moved before."""
    prior = v[max(0, i - int(0.5 * fps)):i + 1]
    return bool(np.all(v[i - 3:i + 1] > fast) and v[i] >= 0.5 * prior.max() and v[i + 1] < 0.1 * v[i])


def on_screen(p, tr):
    return 0 <= p[0] <= tr["width"] and 0 <= p[1] <= tr["height"]


def spans(mask, fps):
    return [[round(a / fps, 2), round(b / fps, 2)] for a, b in runs(mask)]


def exempt(exceptions, n, fps, name, ancestors=()):
    """The sample steps (n - 1) inside an exception window declared for `name` or one of its ancestors."""
    m = np.zeros(n, bool)
    for a, b, obj in exceptions:
        if obj == name or obj in ancestors:
            m[max(0, int(math.ceil(a * fps - 1e-6))):max(0, int(math.floor(b * fps + 1e-6)) + 1)] = True
    return m[:-1] | m[1:]


def measured(ww, ex, fps, row, cover, cover0, a):
    """SPIN over the run's 2 s windows, each on the samples it keeps; marks which steps a kept window measures."""
    for x, y in windows(len(ww), 2 * fps, max(1, fps // 6)):
        cover0[a + x:a + y] = True
        keep = ~ex[x:y]
        if keep.sum() >= 0.5 * (y - x):
            row["spin"] = max(row["spin"], float(np.percentile(ww[x:y][keep], 10)))
            cover[a + x:a + y] |= keep


def turned(ww, dt, n):
    if not len(ww):
        return 0.0
    c = np.concatenate([[0], np.cumsum(ww * dt)])
    return float(np.max(c[min(n, len(ww)):] - c[:len(c) - min(n, len(ww))]))


def analyse(tr, exceptions=()):
    fps = tr["fps"]
    dt = 1 / fps
    cuts = tr.get("cuts") or []
    near_cut = np.zeros(tr["samples"], bool)
    for c in cuts:
        i = int(round(c * fps))
        near_cut[max(0, i - 2):i + 3] = True
    exceptions = [(a, b, obj) for a, b, obj in exceptions]
    fails, report, excepted = [], [], []
    lost_any = np.zeros(max(0, tr["samples"] - 1), bool)

    def account(name, ex, cover, cover0):
        if ex.any():
            lost = cover0 & ~cover & ~ex
            excepted.append({"object": name, "declared": spans(ex, fps), "lost": spans(lost, fps)})
            lost_any[:] |= ex | lost

    def fail(kind, name, value, limit):
        fails.append(f"{kind} {name}: {value} (limit {limit})")

    for o in tr["objects"]:
        d = rows(o["data"], 13)
        pos, quat, scr, vis = d[:, 0:3], d[:, 3:7], d[:, 10:12], d[:, 12] > 0.5
        step = np.linalg.norm(np.diff(pos, axis=0), axis=1)
        ang = quat_angle(quat[:-1], quat[1:])
        jump = (step > TELEPORT_M) | (ang > TELEPORT_RAD)
        ok = vis[:-1] & vis[1:] & ~jump & ~near_cut[:-1] & ~near_cut[1:]
        exm = exempt(exceptions, tr["samples"], fps, o["name"], o.get("ancestors") or ())
        cover, cover0 = np.zeros_like(exm), np.zeros_like(exm)
        w, v = ang / dt, step / dt
        row = {"name": o["name"], "peak": 0.0, "spin": 0.0, "turn": 0.0, "shake_px": 0.0, "wobble": 0.0}
        for a, b in runs(ok):
            ww, vv, ex = w[a:b], v[a:b], exm[a:b]
            wz = np.where(ex, 0.0, ww)
            if len(ww) >= 3:
                row["peak"] = max(row["peak"], float(np.max(np.convolve(wz, np.ones(3) / 3, mode="valid"))))
            measured(ww, ex, fps, row, cover, cover0, a)
            row["turn"] = max(row["turn"], turned(wz, dt, int(round(ROT_WINDOW_S * fps))))
            seg = slice(a, b + 1)
            sx = scr[seg]
            onscreen = np.all(np.abs(sx - [tr["width"] / 2, tr["height"] / 2]) < [tr["width"] * 1.5, tr["height"] * 1.5], axis=1)
            if onscreen.all():
                for k in (0, 1):
                    amp, om = oscillation(sx[:, k], fps, 0.3, ex)
                    if amp > row["shake_px"]:
                        row["shake_px"], row["shake_rad_s"] = amp, om
            q = quat[seg]
            q = q * np.where(np.sum(q * q[0], axis=1) < 0, -1, 1)[:, None]
            rv = 2 * q[:, :3]  # small-angle rotation vector about the run's start
            for k in range(3):
                amp, om = oscillation(rv[:, k] - rv[0, k], fps, 0.001, ex)
                if amp > row["wobble"]:
                    row["wobble"], row["wobble_rad_s"] = amp, om
            if o.get("static"):
                # its own transform never changes: only the camera moves it, so its screen path gets the label limits
                sv = np.linalg.norm(np.diff(scr[seg], axis=0), axis=1) / dt
                for i in range(3, len(sv) - 1):
                    if ex[i - 3:i + 2].any():
                        continue
                    hold = sv[i + 1:i + 1 + int(HOLD_S * fps)]
                    if on_screen(scr[a + i + 1], tr) and abrupt(sv, i, HARD_FAST_PX, fps) and len(hold) == int(HOLD_S * fps) \
                            and hold.max() < 20:
                        fail("HARDSTOP", o["name"], f"{sv[i]:.0f} -> {sv[i + 1]:.0f} px/s on screen at {(a + i + 1) / fps:.2f}s",
                             "a camera move eases into a hold")
                        break
                continue
            for i in range(3, len(vv) - 1):
                if ex[i - 3:i + 2].any():
                    continue
                hold = vv[i + 1:i + 1 + int(HOLD_S * fps)]
                hw = ww[i + 1:i + 1 + int(HOLD_S * fps)]
                if not on_screen(scr[a + i + 1], tr):
                    continue
                if (abrupt(vv, i, HARD_FAST, fps) and len(hold) == int(HOLD_S * fps) and hold.max() < 0.15):
                    fail("HARDSTOP", o["name"], f"{vv[i]:.2f} -> {vv[i + 1]:.2f} units/s at {(a + i + 1) / fps:.2f}s", "a move eases into a hold")
                    break
                if abrupt(ww, i, HARD_FAST_RAD, fps) and len(hw) == int(HOLD_S * fps) and hw.max() < 0.15:
                    fail("HARDSTOP", o["name"], f"{ww[i]:.2f} -> {ww[i + 1]:.2f} rad/s at {(a + i + 1) / fps:.2f}s", "a turn eases into a hold")
                    break
        account(o["name"], exm, cover, cover0)
        if row["spin"] > SPIN_RAD_S:
            fail("SPIN", o["name"], f"{row['spin']:.2f} rad/s for 2 s", f"{SPIN_RAD_S} rad/s")
        if row["turn"] > ROT_MAX:
            fail("ROTATION", o["name"], f"{row['turn']:.2f} rad in {ROT_WINDOW_S} s", f"{ROT_MAX:.2f} rad")
        if row["peak"] > PEAK_RAD_S:
            fail("PEAK", o["name"], f"{row['peak']:.2f} rad/s", f"{PEAK_RAD_S} rad/s")
        if row["shake_px"] > SHAKE_PX:
            fail("SHAKE", o["name"], f"{row['shake_px']:.1f} px at {row.get('shake_rad_s', 0):.0f} rad/s", f"{SHAKE_PX} px over {SHAKE_RAD_S} rad/s")
        if row["wobble"] > WOBBLE_RAD:
            fail("WOBBLE", o["name"], f"{row['wobble']:.3f} rad at {row.get('wobble_rad_s', 0):.0f} rad/s", f"{WOBBLE_RAD} rad over {SHAKE_RAD_S} rad/s")
        report.append({k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})

    cam = rows(tr["camera"], 7)
    cpos, cq = cam[:, :3], cam[:, 3:7]
    cstep = np.linalg.norm(np.diff(cpos, axis=0), axis=1)
    cang = quat_angle(cq[:-1], cq[1:])
    cok = ~((cstep > TELEPORT_M) | (cang > TELEPORT_RAD)) & ~near_cut[:-1] & ~near_cut[1:]
    cexm = exempt(exceptions, len(cpos), fps, "camera")
    ccover, ccover0 = np.zeros_like(cexm), np.zeros_like(cexm)
    camrow = {"shake_m": 0.0, "turn": 0.0, "wobble": 0.0, "peak": 0.0, "spin": 0.0}
    cv = cstep / dt
    for a, b in runs(cok):
        ex = cexm[a:b]
        for k in range(3):
            amp, om = oscillation(cpos[a:b + 1, k], fps, 0.0005, ex)
            camrow["shake_m"] = max(camrow["shake_m"], amp)
        # yaw, pitch and roll: the rotation from the run's start as a small-angle vector, gated like an object's wobble
        rel = relative_rotation(cq[a:b + 1])
        for k in range(3):
            amp, om = oscillation(rel[:, k], fps, 0.0002, ex)
            if amp > camrow["wobble"]:
                camrow["wobble"], camrow["wobble_rad_s"] = amp, om
        ww = cang[a:b] / dt
        wz = np.where(ex, 0.0, ww)
        camrow["turn"] = max(camrow["turn"], turned(wz, dt, int(round(ROT_WINDOW_S * fps))))
        if len(ww) >= 3:
            camrow["peak"] = max(camrow["peak"], float(np.max(np.convolve(wz, np.ones(3) / 3, mode="valid"))))
        measured(ww, ex, fps, camrow, ccover, ccover0, a)
        vv = cv[a:b]
        for i in range(3, len(vv) - 1):
            if ex[i - 3:i + 2].any():
                continue
            hold = vv[i + 1:i + 1 + int(HOLD_S * fps)]
            hw = ww[i + 1:i + 1 + int(HOLD_S * fps)]
            if abrupt(vv, i, HARD_FAST, fps) and len(hold) == int(HOLD_S * fps) and hold.max() < 0.15:
                fail("HARDSTOP", "camera", f"{vv[i]:.2f} -> {vv[i + 1]:.2f} units/s at {(a + i + 1) / fps:.2f}s", "a camera move eases into a hold")
                break
            if abrupt(ww, i, HARD_FAST_RAD, fps) and len(hw) == int(HOLD_S * fps) and hw.max() < 0.15:
                fail("HARDSTOP", "camera", f"{ww[i]:.2f} -> {ww[i + 1]:.2f} rad/s at {(a + i + 1) / fps:.2f}s", "a camera turn eases into a hold")
                break
    account("camera", cexm, ccover, ccover0)
    if camrow["shake_m"] > CAMERA_M:
        fail("SHAKE", "camera", f"{camrow['shake_m']:.4f} units", f"{CAMERA_M} units over {SHAKE_RAD_S} rad/s")
    if camrow["wobble"] > CAMERA_WOBBLE_RAD:
        fail("WOBBLE", "camera", f"{camrow['wobble']:.4f} rad at {camrow.get('wobble_rad_s', 0):.0f} rad/s",
             f"{CAMERA_WOBBLE_RAD} rad over {SHAKE_RAD_S} rad/s")
    if camrow["turn"] > ROT_MAX:
        fail("ROTATION", "camera", f"{camrow['turn']:.2f} rad in {ROT_WINDOW_S} s", f"{ROT_MAX:.2f} rad")
    if camrow["peak"] > PEAK_RAD_S:
        fail("PEAK", "camera", f"{camrow['peak']:.2f} rad/s", f"{PEAK_RAD_S} rad/s")
    if camrow["spin"] > SPIN_RAD_S:
        fail("SPIN", "camera", f"{camrow['spin']:.2f} rad/s for 2 s", f"{SPIN_RAD_S} rad/s")

    labels = []
    for lb in tr.get("labels", []):
        d = rows(lb["data"], 4)
        on = d[:, 3] > 0.05
        v = np.linalg.norm(np.diff(d[:, :2], axis=0), axis=1) / dt
        lrow = {"name": lb["name"], "shake_px": 0.0}
        for a, b in runs(on[:-1] & on[1:] & ~near_cut[:-1] & ~near_cut[1:]):
            for k in (0, 1):
                amp, om = oscillation(d[a:b + 1, k], fps, 0.3)
                lrow["shake_px"] = max(lrow["shake_px"], amp)
            vv = v[a:b]
            for i in range(3, len(vv) - 1):
                hold = vv[i + 1:i + 1 + int(HOLD_S * fps)]
                if abrupt(vv, i, HARD_FAST_PX, fps) and len(hold) == int(HOLD_S * fps) and hold.max() < 20:
                    fail("HARDSTOP", f"label {lb['name']}", f"{vv[i]:.0f} -> {vv[i + 1]:.0f} px/s", "a label eases into place")
                    break
        if lrow["shake_px"] > SHAKE_PX:
            fail("SHAKE", f"label {lb['name']}", f"{lrow['shake_px']:.1f} px", f"{SHAKE_PX} px over {SHAKE_RAD_S} rad/s")
        labels.append(lrow)
    return {"fails": fails, "objects": report, "camera": {k: round(v, 4) for k, v in camrow.items()}, "labels": labels,
            "excepted": {"seconds": round(float(lost_any.sum()) / fps, 2), "spans": spans(lost_any, fps), "objects": excepted[:40]}}


if __name__ == "__main__":
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import timing_checks
    planned = []
    if "--plan" in sys.argv:
        tr = load(sys.argv[1])
        planned = timing_checks.exception_windows(load(sys.argv[sys.argv.index("--plan") + 1]), tr["samples"] / tr["fps"])[0]
    r = analyse(load(sys.argv[1]), [(w["from"], w["to"], w["object"]) for w in planned])
    if "--json" in sys.argv:
        print(json.dumps(r, indent=1))
    else:
        for f in r["fails"]:
            print(f)
        print(f"{len(r['objects'])} objects, {len(r['labels'])} labels, {len(r['fails'])} failures")
    sys.exit(1 if r["fails"] else 0)
