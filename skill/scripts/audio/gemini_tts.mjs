#!/usr/bin/env node
// Gemini TTS: ONE request returning ONE take of the entire script (house taste VO-1) -> mono 16-bit WAV.
// Usage: node gemini_tts.mjs --env <key file | env> --usage <film>/usage.jsonl --model <model> --voice <voice> --prompt <prompt.txt> --out <take.wav> [--attempts 4]
// The prompt file holds the style direction then the script, with brand words as spoken (as the brand pack's pronunciation rule says, SW-5).
// Reads GEMINI_API_KEY from the --env key file (kept outside the film and the output folder), or from the environment
// with --env env; never printed. Appends a usage row {characters, kind:"tts", model, voice, stage (--stage, default
// audio)} to the --usage file for the cost ledger.
// Exit 1 on failure with the HTTP status; on a quota error (429) wait and retry later rather than switching voice (RP-9).
// --root (default: the --out file's film folder) bounds every film file it reads or writes (scripts/safe_io.mjs).
/* global process, console, fetch, Buffer, setTimeout */
import { readFileSync, rmSync, writeSync, openSync, closeSync, constants } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { appendLine, commit, freshTemp, readInput, UnsafePath } from "../safe_io.mjs";

// the base's own variables, as scripts/skill_env.py lists them: an unknown one, or PROMOSKILL_HEADLESS set to anything
// but 1, is refused before anything else runs
const KNOWN_ENV = ["HEADLESS", "TRACE_NO_SANDBOX", "VENV_DIR", "VERSION", "TEST_SITE", "TEST_PYTHON", "TEST_NO_VMAF", "TEST_HEARD"]
  .map((n) => `PROMOSKILL_${n}`);
const unknownEnv = Object.keys(process.env).filter((k) => k.startsWith("PROMOSKILL_") && !KNOWN_ENV.includes(k)).sort();
if (unknownEnv.length) {
  console.error(`gemini_tts.mjs: unknown PROMOSKILL_* variable(s) ${unknownEnv.join(", ")}: that prefix is the skill's own`);
  process.exit(2);
}
if (process.env.PROMOSKILL_HEADLESS !== undefined && process.env.PROMOSKILL_HEADLESS !== "1") {
  console.error("gemini_tts.mjs: PROMOSKILL_HEADLESS must be 1 or unset");
  process.exit(2);
}

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, v, i, a) => (v.startsWith("--") ? [...acc, [v.slice(2), a[i + 1]]] : acc), []),
);
for (const k of ["env", "usage", "model", "voice", "prompt", "out"]) {
  if (!args[k]) {
    console.error(`missing --${k}`);
    process.exit(2);
  }
}
const root = resolve(args.root || dirname(dirname(resolve(args.out))));
const guard = (fn) => { try { return fn(); } catch (e) { if (e instanceof UnsafePath) { console.error(e.message); process.exit(2); } throw e; } };
// one request per take, capped like Chirp 3 HD: the prompt file is written in the film folder, where agents write
const text = guard(() => readInput(args.prompt, root, 64 * 1024)).toString("utf8");
if (Buffer.byteLength(text, "utf8") > 5000) {
  console.error(`the prompt is over 5000 bytes (${Buffer.byteLength(text, "utf8")}): refusing to send it`);
  process.exit(2);
}
const key = args.env === "env"
  ? (process.env.GEMINI_API_KEY || "").trim()
  : (readFileSync(args.env, "utf8").match(/^GEMINI_API_KEY=(.*)$/m) || [])[1]?.trim().replace(/^["']|["']$/g, "");
if (!key) {
  console.error(`no GEMINI_API_KEY in ${args.env}`);
  process.exit(2);
}
const body = {
  contents: [{ parts: [{ text }] }],
  generationConfig: {
    responseModalities: ["AUDIO"],
    speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName: args.voice } } },
  },
};
const attempts = Number(args.attempts || 4);
let lastErr = "";
for (let attempt = 0; attempt < attempts; attempt++) {
  const res = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${args.model}:generateContent`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-goog-api-key": key },
    body: JSON.stringify(body),
  });
  const txt = await res.text();
  if (!res.ok) {
    lastErr = `HTTP ${res.status} ${txt.slice(0, 600)}`;
    await new Promise((r) => setTimeout(r, 4000 * (attempt + 1)));
    continue;
  }
  const j = JSON.parse(txt);
  const part = j.candidates?.[0]?.content?.parts?.find((p) => p.inlineData);
  if (!part) {
    lastErr = "no audio part: " + txt.slice(0, 300);
    await new Promise((r) => setTimeout(r, 3000));
    continue;
  }
  const mime = part.inlineData.mimeType || "";
  const rate = Number((mime.match(/rate=(\d+)/) || [])[1] || 24000);
  const raw = Buffer.from(part.inlineData.data, "base64");
  // the raw bytes and ffmpeg's output go to fresh files beside --out, then are renamed over it (a planted link is replaced)
  const tmp = guard(() => freshTemp(args.out, root, ".raw"));
  const wavTmp = guard(() => freshTemp(args.out, root, ".wav"));
  try {
    const fd = openSync(tmp, constants.O_WRONLY | constants.O_TRUNC | constants.O_NOFOLLOW);
    try { writeSync(fd, raw); } finally { closeSync(fd); }
    const isWav = raw.subarray(0, 4).toString("latin1") === "RIFF";
    if (isWav) {
      execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "wav", "-protocol_whitelist", "file", "-i", tmp, "-ac", "1", "-c:a", "pcm_s16le", wavTmp]);
    } else {
      execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "s16le", "-protocol_whitelist", "file", "-ar", String(rate), "-ac", "1", "-i", tmp, "-ac", "1", "-c:a", "pcm_s16le", wavTmp]);
    }
    guard(() => commit(wavTmp, args.out, root));
  } finally {
    rmSync(tmp, { force: true });
    rmSync(wavTmp, { force: true });
  }
  guard(() => appendLine(
    args.usage,
    JSON.stringify({ kind: "tts", at: new Date().toISOString(), model: args.model, voice: args.voice, characters: text.length, stage: args.stage || "audio" }),
    root,
  ));
  console.log(`ok ${args.model} ${args.voice} ${mime} -> ${args.out}`);
  process.exit(0);
}
console.error(`FAILED ${args.model} ${args.voice}: ${lastErr}`);
process.exit(1);
