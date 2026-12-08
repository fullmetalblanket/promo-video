"""What a pack adapter imports from the base: its arguments, reads from --in, writes into --out and https fetches, each
held to what the adapter's pack.json entry declares. Standard library only.

scripts/run_adapter.py starts an adapter as

  python3 -I <adapter>.py --in <folder> --out <folder> --spec <json> [--plan | --check | --validate] [<adapter flags>]

where --spec is {id, reads, writes, hosts} from the adapter's entry, with headless (true when a host runs the skill
unattended) and base (this skill's scripts/ folder, so pack code imports the base it runs under: a pack reads it from
its own argv, with json.loads on the value after --spec, before it imports anything from the base; this module cannot
do that for it, since the pack imports it from there),
and the adapter flags are the ones the runner passed
on after its own `--` (args(extra=...) declares them). With --validate the adapter reads only job.json and prints
{"errors": [...]}: the problems with the job keys it claims. An adapter calls args() once, then:

- read(a, name): a file `reads` names, from --in (no link followed, regular, singly linked, at most `cap` bytes);
- write(a, name, data): a file `writes` names, or a file inside a folder it names (ending in /), into --out through
  safe_io (a fresh file renamed into place, never written through a planted link);
- fetch(a, url): an https GET of a URL on a host, and under a path prefix, that `hosts` names; a redirect is followed
  only to a URL that passes the same test (or, with redirects=False, refused). `also` adds path prefixes on a host
  `hosts` already names, e.g. from a variable the adapter declares; it never adds a host.

These are the guard in interactive runs. In headless mode, control comes from the host's adapter user and who owns each folder;
these still hold the adapter to its declared files and hosts.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import safe_io  # noqa: E402

DEFAULT_CAP = 64 * safe_io.MB
FETCH_CAP = 64 * safe_io.MB
FETCH_TIMEOUT_S = 30


class Refused(SystemExit):
    pass


def args(argv=None, extra=None):
    """The runner's arguments: in_dir, out_dir, spec, plan, check, validate (and whatever `extra(parser)` adds)."""
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--in", dest="in_dir", required=True)
    ap.add_argument("--out", dest="out_dir", required=True)
    ap.add_argument("--spec", required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--validate", action="store_true")
    if extra:
        extra(ap)
    a = ap.parse_args(argv)
    spec = json.loads(a.spec)
    if not (isinstance(spec, dict) and {"id", "reads", "writes", "hosts"} <= set(spec)):
        raise Refused("adapter_io: --spec must be {id, reads, writes, hosts}")
    a.spec = spec
    a.headless = spec.get("headless") is True
    a.in_dir, a.out_dir = os.path.abspath(a.in_dir), os.path.abspath(a.out_dir)
    return a


def read(a, name, cap=DEFAULT_CAP):
    if name not in a.spec["reads"]:
        raise Refused(f"adapter {a.spec['id']}: {name!r} is not one of its declared reads")
    return safe_io.read_bytes(os.path.join(a.in_dir, name), a.in_dir, cap)


def read_json(a, name, cap=DEFAULT_CAP):
    return json.loads(read(a, name, cap).decode("utf-8"))


def _declared_write(a, name):
    if not isinstance(name, str) or os.path.isabs(name) or os.path.normpath(name) != name or name.startswith(".."):
        return False
    for w in a.spec["writes"]:
        if w.endswith("/") and name.startswith(w) and len(name) > len(w):
            return True
        if name == w:
            return True
    return False


def write(a, name, data):
    """Write `data` (bytes or text) to --out/<name>; `name` must be a declared write or sit inside a declared folder."""
    if not _declared_write(a, name):
        raise Refused(f"adapter {a.spec['id']}: {name!r} is not one of its declared writes")
    path = os.path.join(a.out_dir, name)
    safe_io.makedirs(os.path.dirname(path), a.out_dir)
    return safe_io.write_bytes(path, data, a.out_dir)


def write_json(a, name, obj):
    return write(a, name, json.dumps(obj, indent=1, sort_keys=True) + "\n")


def allowed_url(hosts, url):
    """True when url is https, has no credentials or port other than 443, and its host and path fall under one of
    `hosts` (each a host name with an optional path prefix, e.g. example.com/api). A URL holding whitespace or a control
    character is refused, since the parse drops some of them and the request would not."""
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return False
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return False
    if u.scheme != "https" or u.username or u.password or port not in (None, 443) or not u.hostname:
        return False
    path = urllib.parse.unquote(u.path or "/")
    if "/../" in path + "/" or "\\" in path:
        return False
    for h in hosts:
        host, _, prefix = h.partition("/")
        if u.hostname.lower() != host:
            continue
        if not prefix or path == "/" + prefix.rstrip("/") or path.startswith("/" + prefix.rstrip("/") + "/"):
            return True
    return False


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(self.hosts, newurl):
            raise Refused(f"refusing a redirect to {newurl}: not an https URL on a declared host and prefix")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class TooLarge(ValueError):
    pass


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect to {newurl} refused", headers, fp)


def fetch_hosts(a, also=()):
    """The declared hosts plus each `also` entry (<host>/<path prefix>) whose host the entry already declares. An entry
    that names another host, has no path, or holds .. or a backslash, is dropped."""
    hosts = list(a.spec["hosts"])
    declared = {h.partition("/")[0] for h in hosts}
    for p in also:
        if not isinstance(p, str) or ".." in p or "\\" in p:
            continue
        host, _, prefix = p.strip("/").partition("/")
        if host in declared and prefix:
            hosts.append(f"{host}/{prefix}")
    return hosts


def fetch(a, url, cap=FETCH_CAP, headers=None, also=(), redirects=True, deadline=None):
    """The body of an https GET of `url`, at most `cap` bytes (TooLarge over it). Refused unless the URL (and every
    redirect) is on a declared host and prefix (fetch_hosts with `also`). redirects=False refuses any redirect. With
    `deadline` (time.monotonic seconds) the connection and the whole body must finish by then, else TimeoutError."""
    hosts = fetch_hosts(a, also)
    if not allowed_url(hosts, url):
        raise Refused(f"adapter {a.spec['id']}: refusing {url}: not an https URL on a declared host and prefix")
    urllib.request.install_opener(urllib.request.build_opener(_Redirects(hosts) if redirects else _NoRedirects()))
    timeout = FETCH_TIMEOUT_S if deadline is None else max(0.1, min(FETCH_TIMEOUT_S, deadline - time.monotonic()))
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        final = getattr(r, "geturl", lambda: url)()
        if not allowed_url(hosts, final):
            raise Refused(f"adapter {a.spec['id']}: refusing {url}: it ended at {final}")
        parts, size = [], 0
        while size <= cap:
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f"{url} did not finish in time")
            part = r.read(min(1024 * 1024, cap + 1 - size))
            if not part:
                break
            parts.append(part)
            size += len(part)
    data = b"".join(parts)
    if len(data) > cap:
        raise TooLarge(f"adapter {a.spec['id']}: {url} is over {cap} bytes")
    return data
