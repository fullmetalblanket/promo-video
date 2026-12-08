#!/usr/bin/env python3
"""Lyria RealTime music bed generated to length, with timed sections (steered prompts), so the bed
lifts on the key moment and resolves on the logo (MU-1, MU-3, MU-5, MU-7). Original music only:
never name or imitate a real song, artist or riff.

Usage: python3 scripts/pyrun.py google-genai lyria_realtime.py --env <key file | env> --usage <film>/usage.jsonl --out <take.wav>
         --seed <n> --total <seconds, at most 180> [--sections <sections.json> | --plan <film>/plan.json [--vibe <vibe.txt>]]

sections.json (prompts are steered at the given second of collected audio; the change is heard a few seconds later):
{"bpm": 84, "scale": "D_MAJOR_B_MINOR",
 "base": "elegant cinematic underscore, ...", "negative": "vocals, harsh, distorted guitar, ...",
 "sections": [{"at": 0, "prompt": "intimate, gentle subtle pulse", "weight": 0.8, "density": 0.35, "brightness": 0.62},
              {"at": 19, "prompt": "uplifting lift, rising strings", "weight": 1.3, "density": 0.65, "brightness": 0.88},
              {"at": 41, "prompt": "resolving, calm sustained warm chord, no drums", "weight": 1.5, "density": 0.18, "brightness": 0.6}]}
Without --sections the default bed's prompts are used (the approved generated bed), timed to this film from --plan
(plan.json): the lift is steered LEAD_S before the plan's "key_moment" (film seconds; without one, at the default bed's
own share of the time before the resolve) and the resolve LEAD_S ahead of the logo cut (the second-to-last cut). With
neither --sections nor --plan the default bed's own times (19 s and 41 s) are used, whatever the film's length.
--vibe names a text file holding one short phrase for the base prompt (the brief's music line, e.g. "soft acoustic
warmth"), written by an agent part: only letters, digits, spaces, commas, apostrophes and hyphens are kept, 120
characters at most. It is read only without --sections, and never from the command line.
Reads GEMINI_API_KEY from the --env key file (outside the film and output folder), or the environment with --env env.
Appends {kind:"music", stage} to the --usage file.
Generate two or three seeds and pick by measurement and audition (RP-6); never time-stretch (MU-2).
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("lyria_realtime.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

SR, CH, SW = 48000, 2, 2
MAX_TOTAL_S = 180.0  # hard ceiling on one request's audio, whatever the caller passes
LEAD_S = 4.0  # a steered change is heard a few seconds after it is sent
MIN_SECTION_S = 4.0
VIBE_MAX = 120
DEFAULT_BED = {
    "bpm": 84, "scale": "D_MAJOR_B_MINOR",
    "base": "elegant cinematic underscore, clear warm piano melody, lush legato string ensemble, airy shimmering synth pad, "
            "modern orchestral-electronic hybrid, premium brand film, instrumental",
    "negative": "boomy sub bass, muddy, vocals, ukulele, claps, whistling, cheesy corporate, harsh, distorted guitar",
    "sections": [
        {"at": 0.0, "prompt": "intimate, gentle subtle pulse of soft plucked synth, restrained, spacious", "weight": 0.8, "density": 0.35, "brightness": 0.62},
        {"at": 19.0, "prompt": "uplifting lift, rising strings, shimmering synth arpeggio, light driving pulse, bright and hopeful, soaring", "weight": 1.3, "density": 0.65, "brightness": 0.88},
        {"at": 41.0, "prompt": "resolving, calm sustained warm major chord, soft bells, no drums, gentle ending", "weight": 1.5, "density": 0.18, "brightness": 0.6},
    ],
}


def for_film(cfg, cuts, key_moment=None):
    """`cfg` with its lift and resolve sections timed to a film's cuts (plan.json): the resolve LEAD_S ahead of the logo
    cut, and the lift LEAD_S ahead of `key_moment`, or where the default bed has it in proportion when the plan names none."""
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in cuts)
            and all(b > a for a, b in zip(cuts, cuts[1:]))):
        raise ValueError("plan.json cuts must be at least three rising numbers (0, ..., logo cut, end)")
    opening, lift, resolve = cfg["sections"]
    resolve_at = max(2 * MIN_SECTION_S, cuts[-2] - LEAD_S)
    keyed = isinstance(key_moment, (int, float)) and not isinstance(key_moment, bool) and 0 < key_moment < cuts[-2]
    lift_at = key_moment - LEAD_S if keyed else resolve_at * lift["at"] / resolve["at"]
    lift_at = min(max(MIN_SECTION_S, lift_at), resolve_at - MIN_SECTION_S)
    return {**cfg, "sections": [opening, {**lift, "at": round(lift_at, 1)}, {**resolve, "at": round(resolve_at, 1)}]}


def with_vibe(cfg, text):
    """`cfg` with a short vibe phrase added to its base prompt: the first line of `text`, reduced to letters, digits,
    spaces, commas, apostrophes and hyphens and cut to VIBE_MAX characters. Nothing usable leaves `cfg` as it is."""
    first = next((line for line in str(text).splitlines() if line.strip()), "")
    vibe = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 ,'-]", " ", first)).strip(" ,'-")[:VIBE_MAX].rstrip(" ,'-")
    return {**cfg, "base": f"{cfg['base']}, {vibe}"} if vibe else cfg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", required=True, help="the key file, whose line GEMINI_API_KEY= holds the key, or env for the GEMINI_API_KEY variable")
    ap.add_argument("--usage", required=True, help="the film's usage.jsonl")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--total", type=float, required=True, help="seconds of audio to collect (film length plus about 2 s)")
    ap.add_argument("--sections")
    ap.add_argument("--plan", help="the film's plan.json: without --sections, the default sections are timed to its cuts")
    ap.add_argument("--vibe", help="a text file with one short phrase for the base prompt; read only without --sections")
    ap.add_argument("--stage", default="music", help="the run step this request belongs to (usage.jsonl, cost per stage)")
    ap.add_argument("--root", help="the film folder every input and output must sit in (default: the --usage file's folder)")
    a = ap.parse_args()
    if not 0 < a.total <= MAX_TOTAL_S:
        sys.exit(f"refusing --total {a.total}: it must be over 0 and at most {MAX_TOTAL_S} s (a promo is at most 170 s)")
    a.root = os.path.abspath(a.root) if a.root else os.path.dirname(os.path.abspath(a.usage))
    cfg = DEFAULT_BED
    if a.sections:
        cfg = json.loads(safe_io.guarded(safe_io.read_text, a.sections, a.root, 1024 * 1024))
    else:
        if a.plan:
            plan = json.loads(safe_io.guarded(safe_io.read_text, a.plan, a.root, 1024 * 1024))
            try:
                cfg = for_film(cfg, plan.get("cuts"), plan.get("key_moment"))
            except ValueError as e:
                sys.exit(f"refusing {a.plan}: {e}")
        if a.vibe:
            cfg = with_vibe(cfg, safe_io.guarded(safe_io.read_text, a.vibe, a.root, 4096))
    if a.env == "env":
        key = os.environ.get("GEMINI_API_KEY", "").strip()
    else:
        with open(a.env, encoding="utf-8") as fh:
            m = re.search(r"^GEMINI_API_KEY=(.*)$", fh.read(), re.M)
        key = m.group(1).strip().strip("\"'") if m else ""
    if not key:
        sys.exit(f"no GEMINI_API_KEY in {a.env}")
    asyncio.run(run(key, cfg, a))
    safe_io.guarded(safe_io.append_line, a.usage, json.dumps({"kind": "music", "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                                              "provider": "lyria-realtime-exp", "seconds": a.total, "seed": a.seed,
                                                              "stage": a.stage}), a.root)


def save_wav(path, pcm, root):
    """The collected PCM as a WAV at `path`, written to a fresh file beside it and renamed over it (a planted link is
    replaced, never written through)."""
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CH)
        wf.setsampwidth(SW)
        wf.setframerate(SR)
        wf.writeframes(pcm)
    return safe_io.guarded(safe_io.write_bytes, path, buf.getvalue(), root)


async def run(key, cfg, a):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options={"api_version": "v1alpha"})
    buf = bytearray()
    target = int(a.total * SR * CH * SW)
    secs_list = cfg["sections"]
    scale = getattr(types.Scale, cfg.get("scale", "D_MAJOR_B_MINOR"))

    def conf(s):
        return types.LiveMusicGenerationConfig(bpm=int(cfg.get("bpm", 84)), temperature=1.0, density=s["density"],
                                               brightness=s["brightness"], scale=scale, seed=a.seed)

    def prompts(s):
        return [types.WeightedPrompt(text=cfg["base"], weight=1.0), types.WeightedPrompt(text=s["prompt"], weight=s["weight"]),
                types.WeightedPrompt(text=cfg["negative"], weight=-1.0)]

    async with client.aio.live.music.connect(model="models/lyria-realtime-exp") as session:
        await session.set_weighted_prompts(prompts=prompts(secs_list[0]))
        await session.set_music_generation_config(config=conf(secs_list[0]))
        await session.play()
        nxt = 1

        async def collect():
            nonlocal nxt
            while len(buf) < target:
                async for msg in session.receive():
                    sc = msg.server_content
                    if sc and sc.audio_chunks:
                        for c in sc.audio_chunks:
                            buf.extend(c.data)
                    secs = len(buf) / (SR * CH * SW)
                    if nxt < len(secs_list) and secs >= secs_list[nxt]["at"]:
                        s = secs_list[nxt]
                        nxt += 1
                        await session.set_weighted_prompts(prompts=prompts(s))
                        await session.set_music_generation_config(config=conf(s))
                        print(f"section change sent at {secs:.2f}s collected", flush=True)
                    if len(buf) >= target:
                        return
                await asyncio.sleep(1e-6)
        try:
            await asyncio.wait_for(collect(), timeout=a.total + 40)
        except TimeoutError:
            print("timeout", len(buf), file=sys.stderr)
    save_wav(a.out, bytes(buf[:target]), a.root)
    print(f"BGM: {a.out} ({len(buf[:target]) / (SR * CH * SW):.2f}s)")


if __name__ == "__main__":
    main()
