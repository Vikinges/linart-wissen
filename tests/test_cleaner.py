"""Cleanup rules on real Windows, only inside a new throwaway folder: build\\venv\\Scripts\\python.exe tests\\test_cleaner.py

Every deleting function is wrapped: a path outside the throwaway folder stops the test before anything happens.
Creates and removes one registry key and one autostart entry of its own (LinArtWissenTest). Needs no administrator.
"""
import os
import shutil
import stat
import subprocess
import sys
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import cleaner as c  # noqa: E402

BASE = Path(ROOT.anchor) / "LinArt" / f"wissen-test-{os.getpid()}"
OLD = time.time() - 400 * c.DAY
NAME = "LinArtWissenTest"
passed, failed = 0, []


def ok(cond, what):
    global passed
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if cond:
        passed += 1
    else:
        failed.append(what)


def guard(fn):
    def run(path):
        if not c.inside(path, str(BASE)) or c.norm(path) == c.norm(str(BASE)):
            print("STOP: outside of the test folder:", path)
            os._exit(2)
        return fn(path)
    return run


c.to_recycle_bin = guard(c.to_recycle_bin)
c.delete_cache_entry = guard(c.delete_cache_entry)
c.junk_groups = lambda: [{"key": "temp", "level": "safe", "paths": [str(BASE / "temp")], "aged": True},
                         {"key": "shader", "level": "safe", "paths": [str(BASE / "cache")]}]
c.recycle_bin = lambda drive=None: (0, 0)          # the real recycle bin is never emptied here


def put(rel, data=b"x" * 2000, t=None):
    p = BASE / rel
    os.makedirs(c.lp(str(p.parent)), exist_ok=True)
    with open(c.lp(str(p)), "wb") as f:
        f.write(data)
    if t:
        os.utime(c.lp(str(p)), (t, t))
    return str(p)


def folder_item(name):
    n = c.Scanner(report=False).walk(str(BASE / name), False)
    return c.add_item("folder", path=str(BASE / name), size=n.size, changed=n.changed, lock="")


def why():
    s = c.RESULT["report"]["skipped"]
    return s[0]["why"] if s else ""


try:
    (BASE / "data").mkdir(parents=True)
    c.setup(BASE / "data", [BASE / "app"])

    print("-- protection")
    for p, want in (("C:\\", "system"), (r"C:\Windows\Temp", "system"), (r"C:\Program Files\X", "program"), (c.HOME, "home"),
                    (r"C:\Users", "home"), (c.HOME + r"\Documents", "home"), (c.HOME + r"\Documents\old", ""),
                    (c.HOME + r"\.ssh", "appdata"), (c.LOCAL + r"\Docker", "appdata"), (str(BASE / "data"), "own"), (str(BASE), "own"),
                    (r"C:\Users\somebody\x", "system"), (r"C:\WindowsOld project", ""), (r"C:\PROGRA~1\X", "program"),
                    (r"\\?\C:\Windows\System32", "system"), (r"C:\Users\Default", "system")):
        ok(c.protection(p) == want, f"{p} -> {c.protection(p) or 'free'}")

    print("-- scan")
    put("tree/a/1.bin", b"1" * 5000, OLD), put("tree/b/2.bin", b"2" * 7000)
    n = c.Scanner(keep=0).tree(str(BASE / "tree"), 2)
    ok((n.size, n.files, len(n.kids)) == (12000, 2, 2), "size and number of files")
    ok(time.time() - n.changed < 120, "a fresh copy with an old modification date is not old")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(BASE / "tree" / "loop"), str(BASE / "tree")], capture_output=True)
    ok(c.Scanner(keep=0).tree(str(BASE / "tree"), 2).size == 12000, "junctions are not followed")
    deep = "long/" + "/".join(["very-long-folder-name-" + "x" * 30] * 6) + "/Файл 😀.bin"
    put(deep, b"L" * 3000)
    ok(c.Scanner(keep=0).tree(str(BASE / "long"), 2).size == 3000, "path over 260 characters, Cyrillic, emoji")

    print("-- duplicates")
    a, b, d = put("d/photo.bin", b"q" * 300000), put("d/photo (1).bin", b"q" * 300000), put("d/other.bin", b"q" * 299999 + b"z")
    mid = bytearray(b"q" * 300000)
    mid[100000] = 1
    e, hard = put("d/middle.bin", bytes(mid)), str(BASE / "d" / "hardlink.bin")
    os.link(a, hard)

    def fake_scan():
        c._scan.update({"cands": [(os.path.getsize(p), p, os.stat(p).st_mtime_ns) for p in (a, b, d, e, hard) if os.path.exists(p)],
                        "for": c.SET["dup_mb"], "at": time.time()})
    c.scan_disk = fake_scan
    before = os.stat(a).st_atime_ns
    c.scan_dups()
    g = c.RESULT["dups"]["groups"]
    ok(len(g) == 1 and len(g[0]["files"]) == 2, "one group; hard link and near-duplicates are not in it")
    ok("(1)" not in g[0]["files"][0]["path"] and g[0]["files"][0]["keep"], "the original is proposed to stay")
    ok(os.stat(a).st_atime_ns == before, "the last read date is not changed by comparing")
    ids = [f["id"] for f in g[0]["files"]]
    c.delete_items(ids)
    ok(os.path.exists(a) and os.path.exists(b) and why() == "lastcopy", "all copies selected: none is deleted")
    c.delete_items([ids[1]])
    ok(not os.path.exists(b) and os.path.exists(a) and c.RESULT["report"]["binned"] == 300000, "one copy selected: recycle bin, the other stays")

    print("-- folders")
    f = put("stale/x.bin")
    i = folder_item("stale")
    time.sleep(1.2)
    put("stale/new.bin")
    time.sleep(1.2)
    put("stale/new2.bin")
    c.delete_items([i])
    ok(os.path.exists(f) and why() == "changed", "a folder changed after the scan stays")
    c.delete_items([folder_item("stale")])
    ok(not (BASE / "stale").exists(), "an unchanged folder goes to the recycle bin")
    i = c.add_item("folder", path=str(BASE / "data"), size=1, changed=9e9, lock="")
    c.delete_items([i])
    ok(why() == "protected" and (BASE / "data").is_dir(), "protected folder is refused at deletion")
    i = folder_item("long")
    c.delete_items([i])
    ok(why() == "toolong" and os.path.exists(c.lp(str(BASE / deep))), "a very long path does not fit the recycle bin: skipped without a Windows question")
    c.delete_items([i], permanent=True)
    ok(not os.path.exists(c.lp(str(BASE / "long"))), "... and is deleted for good only after the second confirmation")
    print("      room in the recycle bin:", c.bin_room(str(BASE)))
    put("big/x.bin")
    i, real = folder_item("big"), c.bin_room
    c.bin_room = lambda p: 1000
    c.delete_items([i])
    ok(why() == "toobig" and (BASE / "big" / "x.bin").exists(), "larger than the recycle bin: skipped, stays")
    c.bin_room = real
    put("open/x.bin")
    i = folder_item("open")
    with open(BASE / "open" / "x.bin"):
        c.delete_items([i])
        ok((BASE / "open" / "x.bin").exists() and why() == "inuse", "a folder with an open file is skipped")

    print("-- junk")
    put("temp/new/1.tmp"), put("temp/one.tmp")
    c.scan_junk()
    ok(c.RESULT["junk"]["groups"][0]["count"] == 0, "fresh temp files are kept")
    put("cache/used/1"), put("cache/free/1"), put("cache/ro/1"), put("cache/file.bin"), put("cache/rofile.bin")
    for x in ("cache/ro/1", "cache/rofile.bin"):
        os.chmod(BASE / x, stat.S_IREAD)
    c.scan_junk()
    grp = next(x for x in c.RESULT["junk"]["groups"] if x["key"] == "shader")
    with open(BASE / "cache" / "used" / "1"):
        c.delete_items([grp["id"]])
    left = sorted(os.listdir(BASE / "cache"))
    ok(left == ["used"], f"cache is emptied incl. read-only files, only the one in use stays {left}")
    ok(c.RESULT["report"]["freed"] == 8000 and why() == "inuse", "freed size is reported correctly")
    ok("deleted" in (BASE / "data" / "cleanup-log.txt").read_text(encoding="utf-8"), "log is written")

    print("-- registry and autostart, own entries only")
    key = "Software\\" + NAME
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\sub") as k:
        winreg.SetValueEx(k, "bin", 0, winreg.REG_BINARY, b"\x01\x02")
        winreg.SetValueEx(k, "none", 0, winreg.REG_BINARY, None)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "txt", 0, winreg.REG_SZ, "Привет")
        winreg.SetValueEx(k, "multi", 0, winreg.REG_MULTI_SZ, ["a", "b"])
        winreg.SetValueEx(k, "num", 0, winreg.REG_DWORD, 7)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        want = c._dump(k)
    c.REG.clear()
    c.REG[1] = {"id": 1, "kind": "uninstall", "hive": "HKCU", "key": key, "name": None, "title": NAME, "target": r"C:\no\such.exe", "removable": True}
    ok(c.remove_registry([1]) == 1, "registry key removed")
    ok(c.undo_registry(c.registry_backups()[0]["file"]), "registry key restored")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        ok(c._dump(k) == want, "the restored key is identical")
    ok(not c.undo_registry(r"..\..\x.json"), "a foreign backup path is refused")

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, c.RUN, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, r'"C:\no such folder\wissen-test.exe" -x')
    me = next(r for r in c.autostart() if r["name"] == NAME)
    ok(me["on"] and me["missing"], "a dead autostart entry is found")
    c.set_autostart(me["key"], False)
    ok(not next(r for r in c.autostart() if r["name"] == NAME)["on"], "autostart turned off")
    c.set_autostart(me["key"], True)
    ok(next(r for r in c.autostart() if r["name"] == NAME)["on"], "autostart turned on again")
    ok(not c.set_autostart("HKLM|Run|SecurityHealth", False), "a machine-wide entry is refused")
    r = next(x for x in c.scan_registry() if x["title"] == NAME)
    ok(c.remove_registry([r["id"]]) == 1 and not any(x["name"] == NAME for x in c.autostart()), "the dead entry is removed")

    print("-- web interface")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(c.make_router(lambda: "en"))
    w, h = TestClient(app, raise_server_exceptions=False), {"host": "127.0.0.1:7890", "x-wissen": "1"}
    P = "/api/clean/"
    ok(w.get(P + "state", headers={"host": "evil.example"}).status_code == 403, "foreign host refused")
    ok(w.post(P + "delete", json={"ids": [1]}, headers={"host": "127.0.0.1:7890"}).status_code == 403, "missing header refused")
    ok(w.post(P + "delete", json={"ids": [1]}, headers=h | {"origin": "http://evil.example"}).status_code == 403, "foreign page refused")
    for path, body in (("delete", {"ids": ["x"]}), ("delete", {"ids": 5}), ("delete", {}), ("settings", {"stale_days": "abc"}), ("scan", {"what": "x"}),
                       ("settings", {"stale_gb": None}), ("open", {"id": "x"}), ("open", {}), ("explain", {"id": "x"}), ("registry/remove", {"ids": ["x"]}),
                       ("autostart", {"key": "nonsense", "on": True}), ("autostart", {}), ("registry/undo", {})):
        s = w.post(P + path, json=body, headers=h).status_code
        ok(s < 500, f"bad input {path} {body} -> {s}")
    ok(w.post(P + "settings", json={"stale_gb": 1e999 if False else 5}, headers=h).status_code == 200 and c.SET["stale_gb"] == 5, "settings are saved")
finally:
    for p in ((c.RUN, NAME), (c.APPROVED + r"\Run", NAME)):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, p[0], 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, p[1])
                print("cleaned up", p)
        except OSError:
            pass
    try:
        c._delete_key(winreg.HKEY_CURRENT_USER, "Software\\" + NAME)
    except OSError:
        pass
    if os.path.lexists(BASE / "tree" / "loop"):
        os.rmdir(BASE / "tree" / "loop")
    shutil.rmtree(c.lp(str(BASE)), onexc=c._writable)
    print("test folder removed:", not BASE.exists())
print(f"\n{passed} passed, {len(failed)} failed")
for f in failed:
    print("  FAIL", f)
sys.exit(bool(failed))
