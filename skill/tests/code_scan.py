"""The base's static scanner, a test helper a brand pack's tests import to scan every adapter (standard library only).

  scan(src) -> [(line number, source line, rule)]   every finding of every rule below
  bare_io(src) -> [(line number, source line)]       only the rule on bare file I/O (tests/test_security.py runs it over
                                                     every plain-step script)

Rules:
  bare-io      a file operation that does not go through safe_io: bare open and its os/io/pathlib forms, folder creation
               and removal, temp files placed in a given folder, fd wrapping, aliases of any of these, and subprocess
               calls that overwrite (-y) or copy, move or remove files outside safe_io.tool_output
  socket       an import of a socket-level module (socket, ssl, selectors, asyncio, socketserver)
  http-client  an import of a raw HTTP or network client (urllib.request, http.client, requests, httpx, urllib3,
               aiohttp, ftplib, smtplib, telnetlib, xmlrpc.client, websocket clients): a pack adapter fetches through
               adapter_io.fetch, which holds a URL to the hosts its entry declares
  network-tool a command line (a list or tuple literal, wherever it is built) that starts a network tool (curl, wget,
               gsutil, gcloud, rclone, psql, ssh, scp, sftp, rsync, nc, ncat, netcat, ftp, telnet, aws, az)
  whole-env    a read of the whole environment: os.environ (or os.environb) used other than for one name
               (os.environ[name], os.environ.get/pop/setdefault(name), name in os.environ)

Evading a scan is possible (a string built at run time, a module loaded by name), so pack adapters also sit on a reviewed
security path; the scan catches the plain forms. Each allowed exception is the pack's to name, with its reason, beside the
test that runs the scan.
"""
import ast

FILE_MODULES = ("os", "shutil", "io", "pathlib", "tempfile")
SOCKET_MODULES = ("socket", "ssl", "selectors", "asyncio", "socketserver")
HTTP_MODULES = ("urllib.request", "http.client", "http.server", "requests", "httpx", "urllib3", "aiohttp", "ftplib",
                "smtplib", "telnetlib", "xmlrpc.client", "websocket", "websockets", "pycurl")
NETWORK_TOOLS = ("curl", "wget", "gsutil", "gcloud", "rclone", "psql", "ssh", "scp", "sftp", "rsync", "nc", "ncat",
                 "netcat", "ftp", "telnet", "aws", "az")
ONE_NAME = ("get", "pop", "setdefault")


def _parents(tree):
    parents = {}
    for p in ast.walk(tree):
        for c in ast.iter_child_nodes(p):
            parents[c] = p
    return parents


def bare_io(src):
    """[(line number, source line)] of every file operation in `src` that does not go through safe_io."""
    return [(n, line) for n, line, rule in scan(src) if rule == "bare-io"]


def _module_hit(name, modules):
    return any(name == m or name.startswith(m + ".") for m in modules)


def scan(src):
    tree = ast.parse(src)
    lines = src.splitlines()
    parents = _parents(tree)

    def in_tool_output(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, ast.With) and any(isinstance(i.context_expr, ast.Call)
                                                  and ast.unparse(i.context_expr.func) == "safe_io.tool_output" for i in node.items):
                return True
        return False

    found = []

    def hit(node, rule):
        found.append((node.lineno, lines[node.lineno - 1].strip(), rule))

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if isinstance(node, ast.ImportFrom) and node.module == "urllib":
                names += [f"urllib.{a.name}" for a in node.names]
            if isinstance(node, ast.ImportFrom) and node.module == "http":
                names += [f"http.{a.name}" for a in node.names]
            if any(_module_hit(n, SOCKET_MODULES) for n in names):
                hit(node, "socket")
            if any(_module_hit(n, HTTP_MODULES) for n in names):
                hit(node, "http-client")
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in FILE_MODULES:
                hit(node, "bare-io")
            continue
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os" \
                and node.attr in ("environ", "environb"):
            p = parents.get(node)
            one = (isinstance(p, ast.Subscript) and p.value is node) or \
                  (isinstance(p, ast.Attribute) and p.attr in ONE_NAME and isinstance(parents.get(p), ast.Call)
                   and parents[p].func is p) or \
                  (isinstance(p, ast.Compare) and node in p.comparators and all(isinstance(o, (ast.In, ast.NotIn)) for o in p.ops))
            if not one:
                hit(node, "whole-env")
            continue
        bad = False
        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
            v = ast.unparse(node.value)
            bad = v == "open" or v.split(".")[0] in FILE_MODULES and isinstance(node.value, ast.Attribute)
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            kw = {k.arg for k in node.keywords}
            if name.startswith("safe_io."):
                continue
            if name == "getattr" and node.args and ast.unparse(node.args[0]) in FILE_MODULES:
                bad = True
            elif name == "wave.open":
                bad = not (node.args and ast.unparse(node.args[0]).startswith(("io.BytesIO", "buf")))
            elif name in ("open", "os.fdopen", "os.makedirs", "os.mkdir", "shutil.rmtree", "shutil.copy", "shutil.copy2",
                          "shutil.copyfile", "shutil.copytree", "shutil.move", "os.replace", "os.rename", "os.remove", "os.unlink",
                          "os.link", "os.symlink", "os.truncate"):
                bad = True
            elif name in ("tempfile.mkstemp", "tempfile.mkdtemp", "tempfile.NamedTemporaryFile", "tempfile.TemporaryDirectory"):
                bad = "dir" in kw
            elif name.endswith((".open", ".touch", ".mkdir", ".unlink", ".rmdir", ".symlink_to",
                                ".hardlink_to")) or any(name.endswith(f".{w}_{k}") for w in ("write", "read") for k in ("text", "bytes")):
                bad = True
            elif name.startswith("subprocess.") and node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                words = [e.value for e in node.args[0].elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                bad = (bool(words) and words[0] in ("cp", "mv", "rm", "ln", "install")) or ("-y" in words and not in_tool_output(node))
        elif isinstance(node, (ast.List, ast.Tuple)) and node.elts and isinstance(node.elts[0], ast.Constant) \
                and node.elts[0].value in NETWORK_TOOLS:
            hit(node, "network-tool")  # a command line that starts a network tool, wherever it is built
        if bad:
            hit(node, "bare-io")
    return sorted(found)
