#!/usr/bin/env python3
"""Static motion lint for a promo film (src/film.js): only what is decidable from the code (house taste MO-6).
usage: motion_lint.py [--json] [--plan qa-plan.json] label path/to/film.js [label path ...]

Everything about how things actually move (spin, turn, shake, wobble, hard stops) is measured from the film itself by
trace.mjs and motion_trace.py. This lint checks the code alone, on code tokens only (comments, quoted strings and
template literals are blanked first, so a caption or a comment never trips it):
  EASE             every ease passed to K(t, [[time, value, ease], ...]) resolves to a name, and the name is one of
                   lin, io, ios, o, o5, oe, i, i2, or ob at most twice (plus one ob for each of up to 4 prize or
                   connection moments in --plan's qa-plan "overshoot_moments", when that ob's own key time is a
                   number within 1.5 s of the moment's t, MO-5); an ease it cannot resolve fails
  XFADE            setScreen(dev, A, bright, B, mix) blending two different screens (a state change of one screen,
                   textures sharing a name stem such as homeIdle and homeDone, may blend)
  NONDETERMINISM   Math.random, a computed Math access (Math[...]), Date.now, new Date, performance.now,
                   crypto.getRandomValues or crypto.randomUUID
Read-only. Python 3, stdlib only. Expressions are evaluated with a whitelisted AST walker (no eval/exec).
Exit 1 when any film fails."""
import ast, math, os, re, sys, json
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("motion_lint.py")

ALLOWED_EASE = {"lin", "io", "ios", "o", "o5", "oe", "i", "i2"}   # ob = restricted, below
RESTRICTED = {"ob": 2}                                            # max uses per film (approved: 2 each, the icon pop-in + one check mark)
EXEMPT_KINDS = {"prize", "connection"}                            # the only moments that may add ob uses (MO-5)
EXEMPT_MAX_ROWS = 4                                               # moments counted per film
EXEMPT_WINDOW_S = 1.5                                             # an exempt ob lands this close to its moment's t


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def exempt_moments(plan):
    """The times of a qa-plan's prize and connection moments: its "overshoot_moments" rows [{"kind", "t"}] of those two
    kinds with a numeric t, the first EXEMPT_MAX_ROWS of them. A row of any other kind, or with no time, gives nothing."""
    rows = plan.get("overshoot_moments") if isinstance(plan, dict) else None
    return [x["t"] for x in rows if isinstance(x, dict) and x.get("kind") in EXEMPT_KINDS and number(x.get("t"))][:EXEMPT_MAX_ROWS] \
        if isinstance(rows, list) else []


def exempt_ob(moments, times):
    """How many ob eases the moments exempt: one per moment at most, and only an ob whose own key time resolved to a
    number within EXEMPT_WINDOW_S of that moment (`times`: each ob's key time, None when the code does not give one).
    Every other ob counts against the base cap."""
    left, n = [t for t in times if number(t)], 0
    for m in moments:
        hit = next((t for t in left if abs(t - m) <= EXEMPT_WINDOW_S), None)
        if hit is not None:
            left.remove(hit)
            n += 1
    return n


CLOCKS = re.compile(r"\b(Math\s*\.\s*random|Math\s*\[|Date\s*\.\s*now|new\s+Date\b|performance\s*\.\s*now|crypto\s*\.\s*(?:getRandomValues|randomUUID))")

class Nan(Exception): pass
M = {"PI": math.pi, "sin": math.sin, "cos": math.cos, "abs": abs, "min": min, "max": max, "pow": math.pow, "sqrt": math.sqrt}
CTX = {"src": "", "pos": 0, "timing": {}, "depth": 0}
def rhs_at(src, i):
    d = 0; q = None; j = i
    while j < len(src):
        ch = src[j]
        if q:
            if ch == q: q = None
        elif ch in "\"'`": q = ch
        elif ch in "([{": d += 1
        elif ch in ")]}":
            if d == 0: break
            d -= 1
        elif d == 0 and ch in ",;\n": break
        j += 1
    return src[i:j]
def resolve(name):
    if name == "PI": return math.pi
    if name == "TIMING": return CTX["timing"]
    if CTX["depth"] > 12: raise Nan
    src, pos = CTX["src"], CTX["pos"]
    ms = [m for m in re.finditer(r"(?:\bconst|\blet|,)\s*" + re.escape(name) + r"\s*=(?!=)\s*", src) if m.end() < pos]
    if not ms: raise Nan
    rhs = rhs_at(src, ms[-1].end())
    CTX["depth"] += 1; old = CTX["pos"]; CTX["pos"] = ms[-1].start()
    try: return ev(ast.parse(rhs.strip(), mode="eval").body)
    except Nan: raise
    except Exception: raise Nan
    finally: CTX["depth"] -= 1; CTX["pos"] = old
def ev(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float, str)): return n.value
    if isinstance(n, ast.Name): return resolve(n.id)
    if isinstance(n, ast.Attribute):
        if isinstance(n.value, ast.Name) and n.value.id == "Math" and n.attr in M: return M[n.attr]
        b = ev(n.value)
        if isinstance(b, dict) and n.attr in b: return b[n.attr]
        raise Nan
    if isinstance(n, ast.Subscript):
        b = ev(n.value); i = ev(n.slice)
        try: return b[int(i)] if isinstance(b, list) else b[i]
        except Exception: raise Nan
    if isinstance(n, ast.UnaryOp):
        v = ev(n.operand); return -v if isinstance(n.op, ast.USub) else v
    if isinstance(n, ast.BinOp):
        a, b = ev(n.left), ev(n.right)
        if isinstance(n.op, ast.Add): return a + b
        if isinstance(n.op, ast.Sub): return a - b
        if isinstance(n.op, ast.Mult): return a * b
        if isinstance(n.op, ast.Div): return a / b
        raise Nan
    if isinstance(n, (ast.List, ast.Tuple)): return [ev(e) for e in n.elts]
    if isinstance(n, ast.Call):
        f = ev(n.func)
        if callable(f): return f(*[ev(a) for a in n.args])
    raise Nan
def try_ev(s, pos=None):
    if pos is not None: CTX["pos"] = pos
    CTX["depth"] = 0
    try:
        return ev(ast.parse(s.strip(), mode="eval").body)
    except Exception:
        return None

def match(s, i, o, c):
    d = 0; q = None; j = i
    while j < len(s):
        ch = s[j]
        if q:
            if ch == "\\": j += 1
            elif ch == q: q = None
        elif ch in "\"'`": q = ch
        elif ch == o: d += 1
        elif ch == c:
            d -= 1
            if d == 0: return j
        j += 1
    return -1
def split_top(s):
    out, d, q, cur = [], 0, None, ""
    for ch in s:
        if q:
            cur += ch
            if ch == q: q = None
            continue
        if ch in "\"'": q = ch; cur += ch; continue
        if ch in "([{": d += 1
        if ch in ")]}": d -= 1
        if ch == "," and d == 0: out.append(cur); cur = ""
        else: cur += ch
    if cur.strip(): out.append(cur)
    return out



def blank_non_code(src):
    """src with comments, quoted strings and template literals blanked to spaces, positions kept."""
    out = list(src)
    i, n = 0, len(src)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "
    while i < n:
        c = src[i]
        if c in "\"'`":
            j = i + 1
            while j < n and src[j] != c and (c == "`" or src[j] != "\n"):
                j += 2 if src[j] == "\\" else 1
            blank(i, j + 1)
            i = j + 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
        else:
            i += 1
    return "".join(out)


def lint(path, moments=()):
    with open(path, encoding="utf-8") as fh: src = fh.read()
    CTX["src"] = src; CTX["timing"] = {}
    import os
    tp = os.path.join(os.path.dirname(path), "timing.js")
    if os.path.exists(tp):
        with open(tp, encoding="utf-8") as fh: tt = fh.read()
        a_, b_ = tt.find("{"), tt.rfind("}")
        try: CTX["timing"] = json.loads(tt[a_:b_ + 1])
        except Exception: pass
    code = blank_non_code(src)
    line = lambda i: src.count("\n", 0, i) + 1
    r = {"easeUse": {}, "badEase": [], "unresolvedEase": [], "xfade": [], "jitter": [], "obTimes": []}
    for m in re.finditer(r"\bK\(\s*[A-Za-z_]\w*\s*,\s*\[", code):
        lb = m.end() - 1; rb = match(src, lb, "[", "]")
        if rb < 0: continue
        for k in (k.strip() for k in split_top(src[lb + 1:rb])):
            if not (k.startswith("[") and k.endswith("]")): continue
            parts = split_top(k[1:-1])
            if len(parts) < 3: continue
            e = try_ev(parts[2], m.start())
            if isinstance(e, str):
                r["easeUse"][e] = r["easeUse"].get(e, 0) + 1
                if e == "ob":
                    at = try_ev(parts[0], m.start())
                    r["obTimes"].append(at if number(at) else None)
            else: r["unresolvedEase"].append((line(m.start()), parts[2].strip()[:40]))
    for e, n in r["easeUse"].items():
        if e in ALLOWED_EASE: continue
        if e in RESTRICTED and n - (exempt_ob(moments, r["obTimes"]) if e == "ob" else 0) <= RESTRICTED[e]: continue
        r["badEase"].append((e, n))
    stem = lambda n: re.match(r"[a-z0-9]+", n.split(".")[-1].split("[")[0]).group(0) if re.match(r"[a-z0-9]", n.split(".")[-1]) else n
    for m in re.finditer(r"\bsetScreen\(", code):
        e = match(src, m.end() - 1, "(", ")")
        args = split_top(src[m.end():e]) if e > 0 else []
        if len(args) >= 5 and args[3].strip() not in ("null", "undefined") and stem(args[1].strip()) != stem(args[3].strip()):
            r["xfade"].append((line(m.start()), args[1].strip(), args[3].strip()))
    for m in CLOCKS.finditer(code):
        r["jitter"].append((line(m.start()), re.sub(r"\s+", "", m.group(1))[:30]))
    return r


def verdict(r):
    f = []
    if r["badEase"]: f.append("EASE " + ",".join(f"{e}x{n}" for e, n in r["badEase"]))
    if r["unresolvedEase"]: f.append("EASE-UNRESOLVED " + ";".join(f"L{l}:{x}" for l, x in r["unresolvedEase"][:6]))
    if r["xfade"]: f.append("XFADE " + ";".join(f"L{l}:{a}->{b}" for l, a, b in r["xfade"]))
    if r["jitter"]: f.append("NONDETERMINISM " + ";".join(f"L{l}:{x}" for l, x in r["jitter"]))
    return f


if __name__ == "__main__":
    a = sys.argv[1:]; as_json = False
    if a and a[0] == "--json": as_json = True; a = a[1:]
    extra = []
    if len(a) > 1 and a[0] == "--plan":
        try:
            with open(a[1], encoding="utf-8") as fh: extra = exempt_moments(json.load(fh))
        except (OSError, ValueError): pass
        a = a[2:]
    rows = []
    for i in range(0, len(a), 2):
        r = lint(a[i + 1], extra); f = verdict(r)
        rows.append((a[i], r, f))
    if as_json:
        print(json.dumps({l: r | {"fails": f} for l, r, f in rows}, default=str, indent=1))
    else:
        for l, r, f in rows:
            eu = " ".join(f"{k}:{v}" for k, v in sorted(r["easeUse"].items()))
            print(f"{l:8s} {'PASS' if not f else 'FAIL'}  eases[{eu}]")
            for x in f: print(f"           - {x}")
    sys.exit(1 if any(f for _, _, f in rows) else 0)
