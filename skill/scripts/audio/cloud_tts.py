#!/usr/bin/env python3
"""Google Cloud Text-to-Speech, Chirp 3 HD: ONE request returning ONE take of the entire script (VO-1) -> mono WAV.
The headless default (headless runs never use a free tier).

Usage: python3 scripts/pyrun.py google-auth cloud_tts.py --voice <voice> --text <script.txt>
         --out <take.wav> [--language en-US] [--credentials <service-account.json>]

--voice is a Chirp 3 HD voice: a full name (en-US-Chirp3-HD-Algieba) or the short name (Algieba), which
becomes <language>-Chirp3-HD-<name>. Chirp 3 HD voices share the Gemini voice names, but take no
style prompt: --text is the script only (brand words as spoken, SW-5), and the voice direction is
chosen through the voice itself and checked by measurement and audition (VO-2, RP-6).
Credentials, first that applies: a service account restricted to speech synthesis, never the gcloud config the publish step writes to the
bucket with, and never a personal login (an authorized_user key or the gcloud application-default login is refused):
  --credentials <file>       a service-account JSON key file
  GOOGLE_APPLICATION_CREDENTIALS, or the host's attached service account (google.auth.default)
The account needs only the Text-to-Speech role. The token is never printed. Appends a usage row
{kind:"tts", model:"chirp3-hd", provider:"google-cloud-tts", characters, stage} to usage.jsonl in the --out file's film folder
(the parent of voice-work/). A text over 5000 bytes is refused (one request per take).
"""
import argparse
import base64
import datetime as dt
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402
import skill_env  # noqa: E402

ENDPOINT ="https://texttospeech.googleapis.com/v1/text:synthesize"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"


def key_type(path):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            return json.load(fh).get("type")
    except (OSError, ValueError, AttributeError):
        return None


def credential_refusal(a):
    """Why the credential this run would use is refused, or None. Only a service account (or the host's attached
    one) is accepted: never a personal login, and never the gcloud config the publish step writes to the bucket with."""
    gac = a.credentials or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if gac:
        if key_type(gac) != "service_account":
            return "the TTS credential has to be the JSON key of a service-account limited to speech synthesis"
        return None
    adc = os.path.join(os.path.expanduser("~"), ".config", "gcloud", "application_default_credentials.json")
    if os.path.isfile(adc) and key_type(adc) != "service_account":
        return ("no service-account credential given, and the default credentials here are a personal gcloud login; "
                "pass --credentials <TTS-only service-account JSON>")
    return None


ALLOWED_CREDENTIALS = ("google.oauth2.service_account.Credentials", "google.auth.compute_engine.credentials.Credentials")


def credential_kind_refusal(creds):
    """Why the credential google.auth returned is refused, or None: only a service account (key file) or the
    host's attached compute engine account; a user login, external or impersonated credential is refused, wherever
    google.auth.default found it."""
    kind = f"{type(creds).__module__}.{type(creds).__qualname__}"
    return None if kind in ALLOWED_CREDENTIALS else f"the TTS credential is a {kind}, not a service account"


def text_refusal(a, film):
    """Why the --text or --root this run would voice is refused, or None: never the credential file, and in headless mode
    nothing in a plain/ folder (the credentialed part's HOME and key folder)."""
    text = os.path.realpath(a.text)
    cred = a.credentials or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if cred and text == os.path.realpath(os.path.expanduser(cred)):
        return "--text is the TTS credential file"
    if skill_env.headless():
        for p in (text, os.path.realpath(film)):
            if "plain" in p.split(os.sep):
                return f"{p} is in a plain/ folder"
    return None


def token(a):
    why = credential_refusal(a)
    if why:
        sys.exit(f"refusing: {why}")
    import google.auth
    import google.auth.transport.requests
    if a.credentials:
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(os.path.expanduser(a.credentials), scopes=[SCOPE])
    else:
        creds, _ = google.auth.default(scopes=[SCOPE])
    why = credential_kind_refusal(creds)
    if why:
        sys.exit(f"refusing: {why}")
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def main():
    skill_env.check("cloud_tts.py")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--voice", required=True)
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--language", default="en-US")
    ap.add_argument("--credentials")
    ap.add_argument("--rate", type=int, default=24000)
    ap.add_argument("--stage", default="audio", help="the run step this request belongs to (usage.jsonl, cost per stage)")
    ap.add_argument("--root", help="the film folder every input and output must sit in (default: the --out file's film folder)")
    a = ap.parse_args()
    film = os.path.abspath(a.root) if a.root else os.path.dirname(os.path.dirname(os.path.abspath(a.out)))
    why = text_refusal(a, film)
    if why:
        sys.exit(f"refusing: {why}")
    text = safe_io.guarded(safe_io.read_text, a.text, film, 64 * 1024).strip()
    if len(text.encode("utf-8")) > 5000:
        sys.exit("the script is over 5000 bytes, too long for a single Chirp 3 HD request to voice in one take")
    name = a.voice if "-Chirp3-HD-" in a.voice else f"{a.language}-Chirp3-HD-{a.voice}"
    body = {"input": {"text": text}, "voice": {"languageCode": a.language, "name": name},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": a.rate}}
    import urllib.error
    import urllib.request
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token(a)}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"FAILED {name}: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:400]}")
    out = save_take(base64.b64decode(res["audioContent"]), a.out, a.rate, film)
    log_usage(film, {"kind": "tts", "at": dt.datetime.now(dt.timezone.utc).isoformat(), "model": "chirp3-hd",
                     "provider": "google-cloud-tts", "voice": name, "characters": len(text), "stage": a.stage})
    print(f"ok {name} (google-cloud-tts) -> {out}")


def save_take(raw, out, rate, film):
    """The returned audio written to `out` as 16-bit mono WAV: the raw bytes go to a private temp folder, never the film,
    ffmpeg writes a fresh file beside `out`, and that is renamed over `out` (a planted link is replaced, never written
    through)."""
    with safe_io.private_dir("pv-tts-") as priv:
        raw_f = safe_io.write_bytes(os.path.join(priv, "take.raw"), raw, priv)
        inp = ["-i", raw_f] if raw[:4] == b"RIFF" else ["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", raw_f]
        with safe_io.tool_output(out, film, ".wav") as wav_tmp:
            subprocess.run(["ffmpeg", "-v", "error", "-y", *inp, "-ac", "1", "-c:a", "pcm_s16le", wav_tmp], check=True)
        return os.path.abspath(out)


def log_usage(film, row):
    safe_io.guarded(safe_io.append_line, os.path.join(film, "usage.jsonl"), json.dumps(row), film)


if __name__ == "__main__":
    main()
