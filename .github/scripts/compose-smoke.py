"""Probe the scratch Compose console from inside its network namespace."""
import http.client
import json
import re
import sys
import time
from pathlib import Path


def request(method, path, body=None, cookie=""):
    headers = {"Origin": "http://127.0.0.1:8080"} if method != "GET" else {}
    if cookie:
        headers["Cookie"] = cookie
    if body is not None:
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    with_connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=10)
    try:
        with_connection.request(method, path, body, headers)
        response = with_connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read(1024 * 1024)
    finally:
        with_connection.close()


def api(method, path, body=None, cookie=""):
    return request(method, "/api/console/" + path, body, cookie)


def main():
    status, _, raw = api("GET", "healthz")
    assert status == 200 and json.loads(raw)["build_id"] == sys.argv[1], "wrong console build"

    token = json.loads(Path("/srv/data/config/console.json").read_text(encoding="utf-8"))["access_token"]
    assert re.fullmatch(r"[!-~]{16,64}", token), "installer did not seed the gate"
    status, headers, raw = request("GET", "/")
    assert status == 200 and headers.get("cache-control") == "no-store", "wrong gate page"
    assert b"console-token.ps1" in raw and token.encode() not in raw, "initial password exposed"
    status, headers, _ = api("GET", "guard")
    assert status == 401 and headers.get("x-vl-gate") == "locked", "unauthenticated API"

    status, headers, _ = api("POST", "gate", {"token": token})
    cookie = headers.get("set-cookie", "").split(";", 1)[0]
    assert status == 200 and cookie and "httponly" in headers["set-cookie"].lower(), "session was not issued"
    status, _, raw = request("GET", "/", cookie=cookie)
    script = re.search(rb'src="(/assets/index-[\w-]+\.js)"', raw)
    assert status == 200 and script, "missing installed frontend"
    assert request("GET", script[1].decode())[0] == 401, "unauthenticated asset"
    assert request("GET", script[1].decode(), cookie=cookie)[0] == 200, "missing installed asset"

    for _ in range(30):
        status, _, raw = api("GET", "guard", cookie=cookie)
        assert status == 200, "guard diagnostic unavailable"
        guard = json.loads(raw)
        if guard["guard_ok"] is True:
            assert guard["state"] == "unbound" and not guard["bound"] and not guard["stale"], "incorrect fresh guard diagnostics"
            assert guard["constraint_active"] is True and not guard["connected_tails"], "unexpected QQ runtime state"
            break
        assert guard["guard_ok"] is None, "guard missing"
        time.sleep(4)
    else:
        raise AssertionError("guard diagnostics not written before deadline")

    status, _, raw = api("GET", "dsh/status", cookie=cookie)
    office = json.loads(raw)["data"]
    assert status == 200 and office["state"] == "ready" and office["qq_enabled"] is False, "wrong office defaults"
    status, _, raw = api("POST", "dsh/office", {"op": "read", "path": "smoke.txt"}, cookie)
    assert status == 200 and json.loads(raw)["data"]["result"]["text"] == "synthetic-office-document\n", "office read failed"
    assert api("POST", "dsh/office", {"op": "export", "path": "smoke.txt"}, cookie)[0] == 403, "office write did not recheck authorization"

    assert api("POST", "gate/lock", cookie=cookie)[0] == 200, "could not lock"
    assert api("GET", "guard", cookie=cookie)[0] == 401, "old session survived a lock"
    print("[OK] build identity, initial setup, gate, unbound QQ guard, installed frontend and office")


if __name__ == "__main__":
    main()
