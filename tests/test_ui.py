import json
import socket

import pytest

pytest.importorskip("websockets")  # the `ui` extra; the stdio suite runs without it

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from mock_interview_mcp.ui import LocalUI
from mock_interview_mcp.ui import app as ui_app
from mock_interview_mcp.ui.ws import MAX_FRAME

S1 = "url-shortener-20270102T000000Z"
S2 = "url-shortener-20270102T000001Z"


@pytest.fixture
def ui(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<!doctype html><title>call</title>")
    monkeypatch.setattr(ui_app, "STATIC", tmp_path)
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))  # scenes for these ids find no session here
    local = LocalUI()
    local.start()
    yield local
    local.close()


def base(ui):
    return f"http://127.0.0.1:{ui.port}"


def bootstrap(ui, session_id):
    """Follow the one-use link like a browser; return the interview cookie."""
    r = httpx.get(ui.open_session(session_id), follow_redirects=False)
    assert r.status_code == 303
    return r.cookies["mi_ui"]


def ws(ui, session_id, cookie, origin=None):
    return connect(
        f"ws://127.0.0.1:{ui.port}/interviews/{session_id}/ws",
        origin=origin or base(ui),
        additional_headers={"Cookie": f"mi_ui={cookie}"} if cookie else None,
        open_timeout=5,
    )


def upgrade_status(ui, path, headers):
    """Raw handshake, so Host and Origin can be anything a hostile page could send."""
    lines = [
        f"GET {path} HTTP/1.1",
        "Upgrade: websocket",
        "Connection: Upgrade",
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
        "Sec-WebSocket-Version: 13",
        *(f"{k}: {v}" for k, v in headers.items()),
    ]
    with socket.create_connection(("127.0.0.1", ui.port), timeout=5) as s:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        return int(s.recv(1024).split(b" ", 2)[1])


def recv(conn):
    return json.loads(conn.recv(timeout=5))


def closed_code(conn):
    with pytest.raises(ConnectionClosed) as err:
        conn.recv(timeout=5)
    return err.value.rcvd.code


def test_ui_binds_only_loopback():
    for host in ("0.0.0.0", "::", "::1", "localhost", ""):
        with pytest.raises(ValueError, match="127.0.0.1"):
            LocalUI().start(host=host)
    ui = LocalUI()
    ui.start()
    try:
        assert ui.address == ("127.0.0.1", ui.port) and ui.port > 0
        # start() returned only once the server answers.
        assert httpx.get(f"{base(ui)}/interviews/{S1}").status_code == 403
    finally:
        ui.close()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", ui.port), timeout=1)


def test_host_and_origin_rejection(ui):
    good = base(ui)
    for host in ("localhost:%d" % ui.port, "127.0.0.1", "127.0.0.1:1", "evil.example", "[::1]:%d" % ui.port):
        r = httpx.get(f"{good}/static/missing.js", headers={"Host": host})
        assert r.status_code == 400, host
    with socket.create_connection(("127.0.0.1", ui.port), timeout=5) as s:  # HTTP/1.0 allows no Host at all
        s.sendall(b"GET /static/missing.js HTTP/1.0\r\n\r\n")
        assert int(s.recv(1024).split(b" ", 2)[1]) == 400
    # A rebinding page cannot bootstrap either: the token survives a bad-Host attempt.
    url = ui.open_session(S1)
    assert httpx.get(url, headers={"Host": "evil.example"}, follow_redirects=False).status_code == 400
    assert httpx.get(url, follow_redirects=False).status_code == 303

    cookie = bootstrap(ui, S1)
    path = f"/interviews/{S1}/ws"
    host = f"127.0.0.1:{ui.port}"
    auth = {"Cookie": f"mi_ui={cookie}"}
    assert upgrade_status(ui, path, {"Host": host, "Origin": good, **auth}) == 101
    for headers in (
        {"Host": "evil.example", "Origin": good},
        {"Host": f"localhost:{ui.port}", "Origin": f"http://localhost:{ui.port}"},
        {"Host": host, "Origin": "http://evil.example"},
        {"Host": host, "Origin": f"http://localhost:{ui.port}"},
        {"Host": host, "Origin": f"https://{host}"},
        {"Host": host, "Origin": f"http://127.0.0.1:{ui.port + 1}"},
        {"Host": host, "Origin": "null"},
        {"Host": host},  # no Origin
    ):
        assert upgrade_status(ui, path, {**headers, **auth}) == 403, headers
    with ws(ui, S1, cookie) as conn:  # the good origin is admitted
        ui.publish(S1, {"type": "ended"})
        assert recv(conn) == {"type": "ended"}


def test_bootstrap_cookie_and_replay(ui):
    page = f"{base(ui)}/interviews/{S1}"
    ui.publish(S1, {"type": "speaking", "state": "start"})

    # Anonymous denial first: page and upgrade refuse without a credential.
    assert httpx.get(page).status_code == 403
    assert httpx.get(f"{page}?token=guess").status_code == 403
    with pytest.raises(Exception):
        ws(ui, S1, None)
    with pytest.raises(Exception):
        ws(ui, S1, "forged")

    url = ui.open_session(S1)
    assert url.startswith(page + "?token=")
    r = httpx.get(url, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/interviews/{S1}"  # token stripped
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"
    set_cookie = r.headers["set-cookie"]
    for attr in ("HttpOnly", "SameSite=Strict", f"Path=/interviews/{S1}"):
        assert attr.lower() in set_cookie.lower(), attr
    cookie = r.cookies["mi_ui"]
    assert cookie not in url

    assert httpx.get(url, follow_redirects=False).status_code == 403  # single use
    ok = httpx.get(page, cookies={"mi_ui": cookie})
    assert ok.status_code == 200 and "<title>call</title>" in ok.text
    assert ok.headers["referrer-policy"] == "no-referrer"

    # A token or cookie minted for one interview does not open another.
    other = ui.open_session(S2)
    assert httpx.get(other.replace(S2, S1), follow_redirects=False).status_code == 403
    assert httpx.get(f"{base(ui)}/interviews/{S2}", cookies={"mi_ui": cookie}).status_code == 403
    with pytest.raises(Exception):
        ws(ui, S2, cookie)

    # Replay: a new connection gets the latest state, then live events.
    with ws(ui, S1, cookie) as conn:
        assert recv(conn) == {"type": "speaking", "state": "start"}
        ui.publish(S1, {"type": "speaking", "state": "stop"})
        assert recv(conn) == {"type": "speaking", "state": "stop"}
        ui.publish(S2, {"type": "ended"})  # another interview's event is not delivered
        ui.publish(S1, {"type": "check_in", "text": "How is it going?"})
        assert recv(conn) == {"type": "check_in", "text": "How is it going?"}
        ui.publish(S1, {"type": "ended"})
        assert recv(conn) == {"type": "ended"}
    with ws(ui, S1, cookie) as conn:  # a check-in is of its moment: it is not replayed
        assert [recv(conn), recv(conn)] == [{"type": "speaking", "state": "stop"}, {"type": "ended"}]

    with pytest.raises(ValueError):
        ui.open_session("../etc")
    with pytest.raises(ValueError):
        ui.publish(S1, {"type": "scene", "elements": []})
    with pytest.raises(ValueError):
        ui.publish(S1, {"type": "check_in", "text": 1})

    # Credentials live only in memory: a restarted listener knows none of them.
    ui.close()
    fresh = LocalUI()
    fresh.start()
    try:
        page = f"{base(fresh)}/interviews/{S1}"
        assert httpx.get(page, cookies={"mi_ui": cookie}).status_code == 403
        with pytest.raises(Exception):
            ws(fresh, S1, cookie)
    finally:
        fresh.close()


@pytest.mark.parametrize(
    "frame",
    [
        "not json",
        "[]",
        '{"type": "scene"}',
        '{"type": "scene", "elements": {}}',
        '{"type": "scene", "elements": [1]}',
        '{"type": "scene", "elements": [], "extra": 1}',
        '{"type": "candidate_activity", "speaking": "yes"}',
        '{"type": "candidate_activity", "speaking": 1}',
        '{"type": "speaking", "state": "start"}',
        '{"type": "ended"}',
        '{"type": "check_in", "text": "hi"}',
        b"\x00binary",
        json.dumps({"type": "scene", "elements": [{"text": "x" * MAX_FRAME}]}),
    ],
)
def test_ui_event_validation(ui, frame):
    cookie = bootstrap(ui, S1)
    with ws(ui, S1, cookie) as conn:
        conn.send(json.dumps({"type": "scene", "elements": [{"id": "a", "type": "rectangle"}]}))
        conn.send(json.dumps({"type": "candidate_activity", "speaking": True}))
        ui.publish(S1, {"type": "ended"})
        assert recv(conn) == {"type": "ended"}  # valid events keep the connection open
        conn.send(frame)
        assert closed_code(conn) in (1003, 1007, 1009)
    with ws(ui, S1, cookie) as conn:  # a rejected frame does not revoke the cookie
        assert recv(conn) == {"type": "ended"}


# --- Task 7: the call view and its vendored board -------------------------------------------------

import base64
import fnmatch
import hashlib
import os
import posixpath
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG_STATIC = "mock_interview_mcp/ui/static/"
# Module specifiers as minified esbuild output (ours and Excalidraw's) writes them: `from"x"`, `import"x"`,
# `import("x")`. Prose such as "imported from 'x'" in an error message does not match.
IMPORT = re.compile(r"""(?<![\w$.])(?:from|import)\(?"([^"\s]+)"\)?""")
SPECIFIER = re.compile(r"^(?:\.{0,2}/|(?:@[\w.-]+/)?[\w.-]+(?:/[\w.-]+)*$)")
CSS_URL = re.compile(r"""url\(\s*["']?([^"')]+)["']?\s*\)""")
FONT_URI = re.compile(r"""["'](\./fonts/[^"']+\.woff2)["']""")


def page_parts(html):
    importmap = re.search(r'<script type="importmap">(.*?)</script>', html, re.S).group(1)
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
    policy = {d.split()[0]: d.split()[1:] for d in csp.split(";") if d.strip()}
    return importmap, json.loads(importmap)["imports"], policy


def wheel_files(tmp_path):
    """Build the wheel from a copy, so setuptools' build/ never lands in the checkout."""
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        pytest.skip("uv is needed to build the wheel")
    src = tmp_path / "project"
    shutil.copytree(ROOT / "src", src / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    for name in ("pyproject.toml", "README.md"):
        shutil.copy(ROOT / name, src)
    subprocess.run([uv, "build", "--wheel", "--out-dir", str(tmp_path / "dist"), str(src)], check=True, capture_output=True)
    (wheel,) = (tmp_path / "dist").glob("mock_interview_mcp-*.whl")
    with zipfile.ZipFile(wheel) as z:
        return {n[len(PKG_STATIC) - len("static/"):]: z.read(n) for n in z.namelist() if n.startswith(PKG_STATIC)}


def test_ui_assets_are_local_and_packaged(tmp_path):
    files = wheel_files(tmp_path)  # keyed "static/..."; served at "/static/..."
    assert "static/index.html" in files and "static/interview.js" in files and "static/interview.css" in files
    html = files["static/index.html"].decode()
    importmap, imports, policy = page_parts(html)

    # The browser may reach nothing but this origin: no host, no inline script but the import map.
    digest = base64.b64encode(hashlib.sha256(importmap.encode()).digest()).decode()
    assert policy["default-src"] == ["'none'"]
    assert policy["script-src"] == ["'self'", f"'sha256-{digest}'", "'wasm-unsafe-eval'"]
    for directive in ("connect-src", "font-src", "manifest-src"):
        assert policy[directive] == ["'self'"], directive
    assert policy["frame-src"] == ["'none'"] and policy["object-src"] == ["'none'"]
    for sources in policy.values():
        for source in sources:
            assert source.startswith("'") or source in ("data:", "blob:"), source
    assert "EXCALIDRAW_ASSET_PATH" in files["static/interview.js"].decode()
    assert '"/static/vendor/excalidraw/"' in files["static/interview.js"].decode()

    def resolve(spec, base):
        if spec.startswith(("./", "../", "/")):
            return posixpath.normpath(posixpath.join(posixpath.dirname(base), spec))
        assert spec in imports, f"{base} imports {spec!r}, which the import map does not resolve"
        return imports[spec]

    for target in imports.values():
        assert target.startswith("/static/vendor/"), target
    # Walk every static and lazy import from the page's entry module and every mapped module.
    entries = [m.group(1) for m in re.finditer(r'<script type="module" src="([^"]+)"', html)]
    assert entries == ["/static/interview.js"]
    todo, seen = [*entries, *imports.values()], set()
    while todo:
        url = todo.pop()
        if url in seen:
            continue
        seen.add(url)
        key = url.lstrip("/")
        assert key in files, f"{url} is not in the wheel"
        if not url.endswith(".js"):
            continue
        for spec in IMPORT.findall(files[key].decode()):
            if SPECIFIER.match(spec) and not spec.startswith("data:"):
                todo.append(resolve(spec, url))
    assert "/static/vendor/excalidraw/index.js" in seen
    assert any("/locales/" in u for u in seen) and any("subset-worker" in u for u in seen)

    # Fonts resolve against EXCALIDRAW_ASSET_PATH; CSS urls resolve against their stylesheet.
    fonts = set()
    for key, body in files.items():
        if key.startswith("static/vendor/excalidraw/") and key.endswith(".js"):
            fonts.update(FONT_URI.findall(body.decode()))
    assert len(fonts) > 200
    for font in fonts:
        assert posixpath.normpath("static/vendor/excalidraw/" + font) in files, font
    for key, body in files.items():
        if key.endswith(".css"):
            for ref in CSS_URL.findall(body.decode()):
                if not ref.startswith("data:"):
                    assert posixpath.normpath(posixpath.join(posixpath.dirname(key), ref)) in files, (key, ref)

    # Every vendored package and font is in NOTICE.md and its licence text ships beside it.
    notice = (ROOT / "NOTICE.md").read_text()
    licences = files["static/vendor/THIRD-PARTY-LICENSES.txt"].decode()
    upstream = files["static/vendor/UPSTREAM-LICENSES.txt"].decode()
    upstream_globs = [g.strip() for h in re.findall(r"^={78}\n(.+?) \(", upstream, re.M) for g in h.split(",")]
    for package in json.loads(files["static/vendor/packages.json"]):
        assert f"`{package['name']}` {package['version']}" in notice, package["name"]
        entry = f"{package['name']}@{package['version']} ({package['license']})"
        text = licences.split(entry, 1)[1].split("=" * 78, 2)[1]
        if "see UPSTREAM-LICENSES.txt" in text:  # published without a licence file
            assert any(fnmatch.fnmatch(package["name"], g) for g in upstream_globs), package["name"]
    for font in ("Virgil", "Excalifont", "Cascadia Code", "Comic Shanns", "Assistant", "Liberation Sans",
                 "Lilita One", "Nunito", "Xiaolai SC"):
        assert font in notice and f"\n{font}" in upstream, font
    # Liberation Sans is GPL-2.0 with a font exception: the licence itself must ship, not a link to it.
    liberation = upstream.split("\nLiberation Sans", 1)[1].split("=" * 78, 2)[1]
    for part in ("GNU GENERAL PUBLIC LICENSE\n                       Version 2, June 1991",
                 "TERMS AND CONDITIONS FOR COPYING, DISTRIBUTION AND MODIFICATION", "END OF TERMS AND CONDITIONS"):
        assert part in liberation, part


def test_static_assets_are_served():
    ui = LocalUI()
    ui.start()
    try:
        cookie = bootstrap(ui, S1)
        page = httpx.get(f"{base(ui)}/interviews/{S1}", cookies={"mi_ui": cookie})
        assert page.status_code == 200 and '<script type="importmap">' in page.text
        for path in ("interview.js", "vendor/excalidraw/index.js", "vendor/deps/react.js"):
            r = httpx.get(f"{base(ui)}/static/{path}")
            assert r.status_code == 200 and "javascript" in r.headers["content-type"], path
        assert httpx.get(f"{base(ui)}/static/vendor/excalidraw/fonts/Virgil/Virgil-Regular.woff2").status_code == 200
    finally:
        ui.close()


def chrome():
    for candidate in (
        os.environ.get("CHROME"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.skip("a Chrome or Chromium binary is needed for the browser check")


def test_presence_without_microphone(tmp_path, monkeypatch):
    """Real browser, microphone prompt denied, every non-loopback host unresolvable."""
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))  # the page's scenes find no session here
    ui = LocalUI()
    ui.start()
    try:
        ui.publish(S1, {"type": "speaking", "state": "start"})
        run = subprocess.run(
            [
                chrome(),
                "--headless=new",
                "--no-sandbox",  # the page is ours and every other host is unresolvable; sandboxes nest badly in CI
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={tmp_path / 'profile'}",
                "--use-fake-device-for-media-stream",
                "--deny-permission-prompts",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                "--enable-logging=stderr",
                "--v=0",
                "--virtual-time-budget=15000",
                "--dump-dom",
                ui.open_session(S1),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
    finally:
        ui.close()
    dom, log = run.stdout, run.stderr
    body = re.search(r"<body([^>]*)>", dom).group(1)
    assert 'data-mic="denied"' in body, body  # the prompt was refused and the page says so
    assert 'data-interviewer="speaking"' in body, body  # replayed speaking state drives the orb
    assert 'data-board="ready"' in body and 'data-call="live"' in body, body
    assert 'class="excalidraw' in dom  # the board rendered with no network but loopback
    # Excalidraw lists esm.sh after our asset path for every font; the CSP must block that and nothing else.
    fallback = "https://esm.sh/@excalidraw/excalidraw@0.18.0/dist/prod/fonts/"
    blocked = [line for line in log.splitlines() if "Content Security Policy" in line]
    assert all(fallback in line and "font-src" in line for line in blocked), blocked
    assert "Uncaught" not in log, log[-4000:]


# --- Task 8: the opt-in UI inside the MCP server ---------------------------------------------------

import select
import sys
import time

import anyio
from websockets.asyncio.client import connect as aconnect

from mock_interview_mcp.server import MAX_PULSE, pulse_seconds
from test_server import SCRIPT, content_root, error_text, ok
from test_server import run as run_stdio

STOP = {"type": "speaking", "state": "stop"}


def opener(tmp_path):
    """A BROWSER command that records the URL it is handed, and prints to stdout to prove it cannot reach stdio."""
    script = tmp_path / "opener"
    script.write_text(f'#!/bin/sh\necho "browser noise"\nprintf "%s\\n" "$1" >> "{tmp_path}/opened"\n')
    script.chmod(0o755)
    return str(script)


def test_ui_starts_and_tracks_interview(tmp_path):
    assert pulse_seconds("word " * 1000) == MAX_PULSE == 12
    assert 0 < pulse_seconds("Hi.") < pulse_seconds("How would you generate the short codes?") < 3
    root = content_root(tmp_path / "root")
    env = {"MOCK_INTERVIEW_UI": "1", "BROWSER": opener(tmp_path)}
    seen = {}

    async def turn(s, sid, role, text):
        return await s.call_tool("record_turn", {"session_id": sid, "role": role, "text": text, "is_probe": False})

    async def body(s):
        start = ok(await s.call_tool("start_interview", {"question_id": "url-shortener"}))
        sid, ui_url = start["session_id"], start["ui_url"]
        port = int(re.fullmatch(rf"http://127\.0\.0\.1:(\d+)/interviews/{sid}", ui_url).group(1))
        seen["port"] = port
        (link,) = (tmp_path / "opened").read_text().splitlines()  # the opener alone gets the one-use link
        assert link.startswith(ui_url + "?token=")

        async with httpx.AsyncClient() as http:
            assert (await http.get(ui_url)).status_code == 403  # the clean address needs the cookie
            r = await http.get(link)
            assert r.status_code == 303
            cookie = r.cookies["mi_ui"]
            assert (await http.get(link)).status_code == 403
            assert (await http.get(ui_url)).status_code == 200  # the client kept the cookie

        headers = {"Cookie": f"mi_ui={cookie}"}
        async with aconnect(f"ws://127.0.0.1:{port}/interviews/{sid}/ws", origin=f"http://127.0.0.1:{port}",
                            additional_headers=headers) as conn:

            async def recv(within):
                with anyio.fail_after(within):
                    return json.loads(await conn.recv())

            # A short interviewer turn pulses, then stops on its own after the estimated speaking time.
            began = time.monotonic()
            ok(await turn(s, sid, "interviewer", "Hi."))
            assert await recv(5) == {"type": "speaking", "state": "start"}
            assert await recv(5) == STOP
            assert time.monotonic() - began < pulse_seconds("Hi.") + 2

            # A candidate turn cuts a long pulse short.
            long = "Let us start with the requirements. " * 8  # about 16 s of speech, capped at 12
            ok(await turn(s, sid, "interviewer", long))
            assert await recv(5) == {"type": "speaking", "state": "start"}
            began = time.monotonic()
            ok(await turn(s, sid, "candidate", "Sure."))
            assert await recv(5) == STOP
            assert time.monotonic() - began < 3

            ok(await s.call_tool("end_interview", {"session_id": sid}))
            assert [await recv(5), await recv(5)] == [STOP, {"type": "ended"}]

        # A refused turn is not committed, so it publishes nothing: a reconnect replays the ended state.
        assert "ended" in error_text(await turn(s, sid, "interviewer", "One more thing."))
        async with aconnect(f"ws://127.0.0.1:{port}/interviews/{sid}/ws", origin=f"http://127.0.0.1:{port}",
                            additional_headers=headers) as conn:
            with anyio.fail_after(5):
                assert [json.loads(await conn.recv()) for _ in range(2)] == [STOP, {"type": "ended"}]

    run_stdio(root, body, env=env)  # also fails on anything but JSON-RPC on stdout
    with pytest.raises(OSError):  # the listener died with the MCP process
        socket.create_connection(("127.0.0.1", seen["port"]), timeout=1)


def test_ui_refuses_wider_host(tmp_path):
    root = content_root(tmp_path)
    env = {"PATH": os.environ["PATH"], "MOCK_INTERVIEW_CONTENT_ROOT": str(root), "MOCK_INTERVIEW_UI": "1"}
    for host, port in (("0.0.0.0", "0"), ("localhost", "0"), ("127.0.0.1", "not-a-port")):
        p = subprocess.run(
            [str(SCRIPT)],
            env={**env, "MOCK_INTERVIEW_UI_HOST": host, "MOCK_INTERVIEW_UI_PORT": port},
            input="", capture_output=True, text=True, timeout=30,
        )
        assert p.returncode != 0 and p.stdout == "", (host, port)
        assert "MOCK_INTERVIEW_UI" in p.stderr, p.stderr


def test_ui_unusable_port_exits_cleanly(tmp_path):
    """A busy or out-of-range port ends the launch with a message naming the setting: no traceback, no stdout."""
    root = content_root(tmp_path)
    env = {"PATH": os.environ["PATH"], "MOCK_INTERVIEW_CONTENT_ROOT": str(root), "MOCK_INTERVIEW_UI": "1"}
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        for port in (str(busy.getsockname()[1]), "70000"):
            p = subprocess.run([str(SCRIPT)], env={**env, "MOCK_INTERVIEW_UI_PORT": port},
                               input="", capture_output=True, text=True, timeout=30)
            assert p.returncode != 0 and p.stdout == "", port
            assert "MOCK_INTERVIEW_UI_PORT" in p.stderr and "Traceback" not in p.stderr, p.stderr


@pytest.mark.parametrize("error", [PermissionError(13, "Permission denied"), RuntimeError("interview UI failed to start")])
def test_ui_start_failure_exits_with_message(monkeypatch, error):
    """A privileged port and a failed readiness wait, which no test can provoke portably, exit the same way."""
    from mock_interview_mcp.server import _start_ui

    def fail(self, host, port):
        raise error

    monkeypatch.setattr(LocalUI, "start", fail)
    monkeypatch.setenv("MOCK_INTERVIEW_UI", "1")
    monkeypatch.delenv("MOCK_INTERVIEW_UI_HOST", raising=False)
    monkeypatch.delenv("MOCK_INTERVIEW_UI_PORT", raising=False)
    with pytest.raises(SystemExit, match="MOCK_INTERVIEW_UI_PORT") as e:
        _start_ui()
    assert str(error) in str(e.value)


def test_call_view_handlers():
    """The page's own handlers against a fake socket and microphone: scene feed, size warning, orb, mic release."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed to run the call view's handlers")
    run = subprocess.run([node, str(ROOT / "tests" / "call_view.mjs"), str(ROOT / "src" / PKG_STATIC / "interview.js")],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr


class DevTools:
    """Chrome's DevTools protocol over --remote-debugging-pipe (fds 3 and 4): no debugging port is opened."""

    def __init__(self, args):
        to_chrome, self._out = os.pipe()
        self._in, from_chrome = os.pipe()
        # sh renumbers the pipe ends to the fds Chrome reads and writes.
        self.proc = subprocess.Popen(["/bin/sh", "-c", f'exec "$0" "$@" 3<&{to_chrome} 4>&{from_chrome}', *args],
                                     pass_fds=(to_chrome, from_chrome), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        os.close(to_chrome)
        os.close(from_chrome)
        self._buf, self._id = b"", 0
        self.timeout = 30

    def call(self, method, session=None, **params):
        self._id += 1
        message = {"id": self._id, "method": method, "params": params, **({"sessionId": session} if session else {})}
        os.write(self._out, json.dumps(message).encode() + b"\0")
        deadline = time.monotonic() + self.timeout
        while True:
            # Checked per message too, so a stream of unrelated events cannot hold the call open.
            assert time.monotonic() < deadline, f"no reply to {method}"
            while b"\0" not in self._buf:
                left = deadline - time.monotonic()
                # A browser can hold the pipe open without replying: never block in read past the deadline.
                assert left > 0 and select.select([self._in], [], [], left)[0], f"no reply to {method}"
                chunk = os.read(self._in, 1 << 16)
                assert chunk, f"Chrome exited during {method}"
                self._buf += chunk
            raw, self._buf = self._buf.split(b"\0", 1)
            reply = json.loads(raw)
            if reply.get("id") == self._id:
                assert "error" not in reply, reply
                return reply["result"]

    def evaluate(self, session, expression):
        result = self.call("Runtime.evaluate", session, expression=expression, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in result, result
        return result["result"].get("value")

    def close(self):
        os.close(self._out)
        os.close(self._in)
        self.proc.kill()
        self.proc.wait()


def test_devtools_call_gives_up_at_its_deadline():
    """A browser that holds the pipe open, silent or sending only unrelated events, fails the call on time."""
    for child in (["/bin/sleep", "10"], ["/bin/sh", "-c", "while :; do printf '{}\\0' >&4; done"]):
        tools = DevTools(child)
        tools.timeout = 0.5
        start = time.monotonic()
        try:
            with pytest.raises(AssertionError, match="no reply to Browser.getVersion"):
                tools.call("Browser.getVersion")
        finally:
            tools.close()
        assert time.monotonic() - start < 5, child


# Opens More tools → Mermaid to Excalidraw, then lists every link on the page that leaves this origin.
OPEN_MERMAID = r"""(async () => {
  const until = async (find) => {
    for (let i = 0; i < 200; i++) { const found = find(); if (found) return found; await new Promise(r => setTimeout(r, 50)); }
    throw new Error("timed out: " + find);
  };
  await until(() => document.body.dataset.board === "ready" && document.querySelector(".App-toolbar__extra-tools-trigger"));
  document.querySelector(".App-toolbar__extra-tools-trigger").click();
  const item = await until(() => [...document.querySelectorAll(".dropdown-menu-item")]
    .find(b => b.textContent.includes("Mermaid to Excalidraw")));
  item.click();
  const desc = await until(() => document.querySelector(".ttd-dialog-desc"));
  await new Promise(r => setTimeout(r, 200));
  return {
    docs: [...desc.querySelectorAll("a")].map(a => a.textContent.replace(/[\s,]/g, "")),
    editor: !!document.querySelector(".ttd-dialog-input"),
    offOrigin: [...document.querySelectorAll("a[href]")].filter(a => a.origin !== location.origin).map(a => a.href),
  };
})()"""


def test_board_tools_link_nowhere_off_origin(tmp_path, monkeypatch):
    """Real browser: the built-in Mermaid tool keeps its local editor, and its docs links no longer navigate."""
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(tmp_path))  # the page's scenes find no session here
    ui = LocalUI()
    ui.start()
    browser = None
    try:
        browser = DevTools([
            chrome(), "--headless=new", "--no-sandbox", "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={tmp_path / 'profile'}", "--deny-permission-prompts",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--remote-debugging-pipe",
        ])
        target = browser.call("Target.createTarget", url="about:blank")["targetId"]
        session = browser.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        browser.call("Page.navigate", session, url=ui.open_session(S1))  # returns once the call view is committed
        found = browser.evaluate(session, OPEN_MERMAID)
    finally:
        if browser:
            browser.close()
        ui.close()
    assert found["editor"], found  # the local Mermaid editor is still there
    assert found["docs"] == ["Flowchart", "Sequence", "Class"], found  # the links' text stays, as plain text
    assert found["offOrigin"] == [], found


def test_check_in_and_lint_reach_cli_without_voice(tmp_path, monkeypatch):
    """No VoiceMode: the listener's timers decide the check-in, the browser gets it as text, and the CLI gets it,
    with lint questions it has not had, from its next committed record_turn. A superseded tab feeds nothing, and
    end_interview freezes the board and stops the timers."""
    import functools

    from mock_interview_mcp import server, turntaking
    from mock_interview_mcp.diagram import lint, normalise
    from mock_interview_mcp.session import load

    root = content_root(tmp_path)
    monkeypatch.setenv("MOCK_INTERVIEW_CONTENT_ROOT", str(root))
    monkeypatch.setattr(turntaking, "QUIET_S", 0.5)  # 12 s of quiet, scaled down; the 3 s windows stay as they are
    monkeypatch.setattr(server, "_open_browser", lambda url: None)
    local = LocalUI()
    local.start()
    monkeypatch.setattr(server, "_ui", local)

    def call(tool, **kw):
        return anyio.run(functools.partial(getattr(server, tool), **kw))

    def saved(revision):
        graph = root / "sessions" / sid / "graph.json"
        deadline = time.monotonic() + 5
        while not (graph.exists() and json.loads(graph.read_text())["revision"] == revision):
            assert time.monotonic() < deadline, f"revision {revision} never saved"
            time.sleep(0.05)

    api = [{"id": "a", "type": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60},
           {"id": "a-t", "type": "text", "text": "API", "containerId": "a"}]
    blank = {"id": "u", "type": "rectangle", "x": 300, "y": 0, "width": 100, "height": 60}
    board = [*api, blank]
    loose = {"id": "r", "type": "arrow", "x": 100, "y": 30, "points": [[0, 0], [150, 0]],
             "startBinding": {"elementId": "a"}, "endBinding": None, "endArrowhead": "arrow"}
    db = [{"id": "d", "type": "rectangle", "x": 0, "y": 200, "width": 100, "height": 60},
          {"id": "d-t", "type": "text", "text": "DB", "containerId": "d"}]
    board2 = [*board, loose, *db]
    quiet = json.dumps({"type": "candidate_activity", "speaking": False})
    try:
        sid = call("start_interview", question_id="url-shortener")["session_id"]
        cookie = bootstrap(local, sid)
        turn = {"session_id": sid, "role": "candidate", "text": "Let me sketch it.", "is_probe": False}
        with ws(local, sid, cookie) as old, ws(local, sid, cookie) as conn:
            # The older tab is superseded by the newer one: its mic reports and scenes are dropped.
            old.send(quiet)
            old.send(json.dumps({"type": "scene", "elements": [*api, {**blank, "x": 900}]}))
            old.send("not json")
            assert closed_code(old) == 1007  # frames are handled in order, so both came before this
            time.sleep(1)  # past the debounce: an accepted scene would be saved by now
            assert not (root / "sessions" / sid).exists()

            # Quiet while sketching: the browser is asked, as text.
            conn.send(quiet)
            conn.send(json.dumps({"type": "scene", "elements": board}))
            assert recv(conn) == {"type": "check_in", "text": turntaking.CHECK_IN}
            saved(1)

            # A refused turn hands over nothing; the next committed turn gets the check-in and the lint, once.
            with pytest.raises(Exception, match="bogus"):
                call("record_turn", **turn, covered_items=["bogus"])
            got = call("record_turn", **turn)
            assert got["check_in"] == turntaking.CHECK_IN
            assert got["diagram_questions"] == lint(board) == ["What is the unlabeled rectangle?"]
            assert recv(conn) == STOP
            again = call("record_turn", **turn)
            assert "check_in" not in again and "diagram_questions" not in again
            assert recv(conn) == STOP

            # New lint only: the question already asked is not repeated.
            conn.send(json.dumps({"type": "scene", "elements": board2}))
            saved(2)
            fresh = call("record_turn", **turn)["diagram_questions"]
            assert fresh == sorted(set(lint(board2)) - set(lint(board))) and fresh
            assert recv(conn) == STOP

            # The end freezes what was drawn and stops the timers: speech rearms the policy, yet nothing more comes.
            call("end_interview", session_id=sid)
            assert [recv(conn), recv(conn)] == [STOP, {"type": "ended"}]
            frozen = load(sid).diagram
            assert frozen == normalise(board2).mermaid()
            for frame in ({"type": "candidate_activity", "speaking": True}, json.loads(quiet),
                          {"type": "scene", "elements": api}):
                conn.send(json.dumps(frame))
            with pytest.raises(TimeoutError):
                conn.recv(timeout=1.5)
            assert load(sid).diagram == frozen
            assert json.loads((root / "sessions" / sid / "graph.json").read_text())["revision"] == 2
    finally:
        local.close()
