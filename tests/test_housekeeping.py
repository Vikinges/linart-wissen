"""Second part of the cleanup, only inside a new throwaway folder: build\\venv\\Scripts\\python.exe tests\\test_housekeeping.py

The "other drive" is a second folder in the same place. Docker and LM Studio are only read.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import cleaner as c  # noqa: E402
import housekeeping as hk  # noqa: E402

BASE = Path(ROOT.anchor) / "LinArt" / f"wissen-test-{os.getpid()}"
DISK = BASE / "otherdrive"
OLD = time.time() - 100 * c.DAY
passed, failed = 0, []


def ok(cond, what):
    global passed
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    passed += bool(cond)
    if not cond:
        failed.append(what)


def guard(fn):
    def run(path):
        if not c.inside(path, str(BASE)) or c.norm(path) == c.norm(str(BASE)):
            print("STOP: outside of the test folder:", path)
            os._exit(2)
        return fn(path)
    return run


c.to_recycle_bin, c.delete_cache_entry = guard(c.to_recycle_bin), guard(c.delete_cache_entry)


def put(rel, data=b"x" * 2000, t=None):
    p = BASE / rel
    os.makedirs(c.lp(str(p.parent)), exist_ok=True)
    with open(c.lp(str(p)), "wb") as f:
        f.write(data)
    if t:
        os.utime(c.lp(str(p)), (t, t))
    return str(p)


def node(rel):
    return c.Scanner(report=False).walk(str(BASE / rel), False)


def item(rel, kind="folder"):
    n = node(rel)
    return c.add_item(kind, path=str(BASE / rel), size=n.size, changed=n.changed, lock="")


def why():
    s = c.RESULT["report"]["skipped"]
    return s[0]["why"] if s else ""


def git(*a):
    return subprocess.run(["git", *a], cwd=BASE / "p" / "repo", capture_output=True).returncode


try:
    (BASE / "data").mkdir(parents=True)
    DISK.mkdir()
    c.setup(BASE / "data", [BASE / "app"])

    print("-- builds")
    put("p/web/package.json"), put("p/web/node_modules/a/index.js"), put("p/web/dist/app.js")
    put("p/photos/build/holiday.jpg")                                     # just a folder called build
    put("p/py/requirements.txt"), put("p/py/venv/pyvenv.cfg"), put("p/py/venv/Scripts/python.exe")
    put("p/rel/setup.py"), put("p/rel/dist/MyApp-Setup-1.0.exe")
    put("p/repo/package.json"), put("p/repo/build/make.ps1"), put("p/repo/dist/out.js"), put("p/repo/.gitignore", b"dist/\n")
    git("init", "-q"), git("add", "-A")
    (BASE / "p/live").mkdir()
    put("p/web/node_modules/tool/package.json"), put("p/web/node_modules/tool/dist/x.js")
    put("p/web/src/assets/package.json"), put("p/web/src/assets/node_modules/x.js")
    put("p/live/requirements.txt"), put("p/live/venv/pyvenv.cfg"), put("p/live/venv/Scripts/run.exe")
    names = ["web/node_modules", "web/dist", "photos/build", "py/venv", "rel/dist", "repo/build", "repo/dist", "live/venv", "web/node_modules/tool/dist", "web/src/assets/node_modules"]
    real = hk.busy_paths
    hk.busy_paths = lambda: [c.norm(str(BASE / "p/live/venv/Scripts/run.exe"))]
    got = {os.path.relpath(b["path"], BASE / "p").replace("\\", "/"): b for b in hk.find_builds([node("p/" + x) for x in names])}
    hk.busy_paths = real
    ok(got["web/node_modules"]["level"] == "safe", "node_modules next to package.json: can be deleted")
    ok("web/node_modules/tool/dist" not in got, "a folder inside of a found one is not counted twice")
    ok("web/src/assets/node_modules" not in got, "files shipped with the program are not touched")
    ok("photos/build" not in got, "an ordinary folder called build is not touched")
    ok("repo/build" not in got, "build folder that belongs to the git project is not touched")
    ok(got["repo/dist"]["level"] == "safe", "dist ignored by git: can be deleted")
    ok(got["web/dist"]["level"] == "careful" and "nogit" in got["web/dist"]["notes"], "dist without git: careful")
    ok(got["rel/dist"]["level"] == "careful" and "release" in got["rel/dist"]["notes"], "dist with a finished setup: careful")
    ok(got["py/venv"]["level"] == "careful", "venv: careful, a program may start from it")
    ok(got["live/venv"]["lock"] == "running", "venv of a running program: locked")
    ok(c.ITEMS[got["web/dist"]["id"]]["kind"] == "folder" and c.ITEMS[got["repo/dist"]["id"]]["kind"] == "build", "careful ones go to the recycle bin")
    c.delete_items([got["repo/dist"]["id"]])
    ok(not (BASE / "p/repo/dist").exists() and c.RESULT["report"]["freed"] == 2000, "build deleted, freed size reported")

    print("-- growth")
    G = c.GB
    old = {"C:\\": 100 * G, "C:\\a": 50 * G, "C:\\a\\x": 40 * G, "C:\\b": 20 * G, "C:\\gone": 5 * G}
    new = {"C:\\": 108 * G, "C:\\a": 62 * G, "C:\\a\\x": 52 * G, "C:\\b": 20 * G, "C:\\n": 1 * G}
    rows = {r["path"]: r for r in hk.growth(old, new)}
    ok(rows["C:\\a\\x"]["delta"] == 12 * G and "C:\\a" not in rows, "the deepest folder that grew is named")
    ok(rows["C:\\gone"]["gone"] and rows["C:\\n"]["new"] and "C:\\b" not in rows, "new and deleted folders, unchanged ones not")
    root = node("p")
    ok(hk.remember([root]) is None, "first scan: nothing to compare yet")
    h = json.loads((BASE / "data/history.json").read_text(encoding="utf-8"))
    h[0]["t"] -= 7 * c.DAY
    (BASE / "data/history.json").write_text(json.dumps(h), encoding="utf-8")
    r = hk.remember([root])
    ok(r and r["rows"] == [] and len(json.loads((BASE / "data/history.json").read_text(encoding="utf-8"))) == 2, "a week later: compared, both kept")

    print("-- LM Studio, only read")
    m = hk.lm_models()
    print("      " + "; ".join(f'{x["name"].split("/")[-1][:28]} {x["used"] or "never"} {x["lock"]}' for x in m["models"]))
    ok(all(x["size"] for x in m["models"]), f'{len(m["models"])} models listed')
    ok(not hk.model_allowed(hk.lm_folder()) and not hk.model_allowed(c.HOME + r"\.lmstudio\credentials\x")
       and not hk.model_allowed(hk.lm_folder() + r"\a\b\..\..\..\credentials"), "only single model folders may be deleted")

    print("-- move to another drive")
    deep = "m/src/" + "/".join(["long-name-" + "y" * 40] * 5) + "/Файл 😀.bin"
    put(deep, os.urandom(9_000_000), OLD), put("m/src/a.txt", b"hello", OLD), (BASE / "m/src/empty").mkdir()
    os.chmod(BASE / "m/src/a.txt", 0o444)
    before = hk._listing(str(BASE / "m/src"))
    dst = str(DISK / hk.ARCHIVE / "C" / str(BASE / "m/src")[3:])
    hk.move_items([item("m/src")], str(DISK))
    after = hk._listing(dst)
    ok(not (BASE / "m/src").exists() and sorted(before[0]) == sorted(after[0]) and sorted(before[1]) == sorted(after[1]),
       "everything arrived: names, sizes, dates, empty and read-only")
    ok(len(hk.moved_list()) == 1, "the move is written down")
    hk.move_back(dst)
    ok(sorted(hk._listing(str(BASE / "m/src"))[1]) == sorted(before[1]) and not os.path.exists(c.lp(dst)) and not hk.moved_list(), "moved back")

    def refused(reason, what, change=None, undo=None):
        i = item("m/src")
        if change:
            change()
        hk.move_items([i], str(DISK))
        ok(why() == reason and node("m/src").size >= 9_000_005 and not os.path.exists(c.lp(dst + ".wissen-part")), what)
        if undo:
            undo()
    with open(BASE / "m/src/a.txt"):
        refused("inuse", "folder in use: stays")
    copy = hk._copy

    def broken(a, b):
        copy(a, b)
        raise hk.Refused("damaged")
    hk._copy = broken
    refused("damaged", "a damaged copy: the source stays, the copy is removed")

    def stop(a, b):
        c._cancel.set()
        copy(a, b)
    hk._copy = stop
    try:
        hk.move_items([item("m/src")], str(DISK))
        ok(False, "Stop")
    except c.Cancelled:
        ok(sorted(hk._listing(str(BASE / "m/src"))[1]) == sorted(before[1]) and not os.path.exists(c.lp(dst + ".wissen-part")) and not os.path.exists(c.lp(dst)),
           "Stop during the move: the source is complete, no rest on the other drive")
    c._cancel.clear()

    def busy(a, b):
        copy(a, b)
        put("m/src/new-file.txt")
    hk._copy = busy
    refused("changed", "written into during the move: stays")
    hk._copy = copy
    os.remove(BASE / "m/src/new-file.txt")
    usage = shutil.disk_usage
    shutil.disk_usage = lambda p: type("U", (), {"free": 1000, "total": 1})
    refused("nospace", "not enough space: stays")
    shutil.disk_usage = usage
    put("other/x")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(BASE / "m/src/link"), str(BASE / "other")], capture_output=True)
    refused("links", "folder with links: stays", undo=lambda: os.rmdir(BASE / "m/src/link"))
    os.makedirs(c.lp(dst))
    refused("exists", "target exists: nothing is overwritten")

    print("-- one copy for all")
    data = os.urandom(3_000_000)
    a, b, x = put("s/diktat/model.bin", data), put("s/voice/model.bin", data), put("s/doc/film.mp4", data)

    def scan():
        c._scan.update({"cands": [(os.path.getsize(p), p, os.stat(p).st_mtime_ns) for p in (a, b, x)], "for": c.SET["dup_mb"], "at": time.time()})
    c.scan_disk = scan
    c.scan_dups()
    f = {r["path"]: r for r in c.RESULT["dups"]["groups"][0]["files"]}
    ok(f[a]["model"] and f[b]["model"] and not f[x]["model"], "only AI models may be shared")
    hk.share_items([f[x]["id"]])
    ok(why() == "protected" and os.stat(x).st_nlink == 1, "a film is refused")
    hk.share_items([f[b]["id"]])
    ok(os.stat(a).st_ino == os.stat(b).st_ino or os.stat(b).st_nlink == 2, "two names, one file on the disk")
    ok(open(b, "rb").read() == data and c.RESULT["report"]["freed"] == 3_000_000, "content is the same, freed size reported")
    c.scan_dups()
    ok(all(r["path"] != b for g in c.RESULT["dups"]["groups"] for r in g["files"]) or len(c.RESULT["dups"]["groups"][0]["files"]) == 2, "a shared model no longer counts as a duplicate")
    os.remove(a)
    ok(open(b, "rb").read() == data, "deleting one name leaves the other working")
    put("s/diktat/model.bin", data)
    c.scan_dups()
    f = {r["path"]: r for r in c.RESULT["dups"]["groups"][0]["files"]}
    with open(b, "rb"):
        hk.share_items([f[b]["id"]])
        ok(why() in ("inuse", "") and open(b, "rb").read() == data, f"model in use: file stays valid ({why() or 'shared'})")
    put("s/voice/model.bin", data[:-1] + b"!")
    os.utime(b, ns=(1, next(o for o in [f[b]])and c.ITEMS.get(f[b]["id"], {"mtime_ns": 5})["mtime_ns"]))
    if f[b]["id"] in c.ITEMS:
        hk.share_items([f[b]["id"]])
        ok(why() == "changed" and open(b, "rb").read()[-1:] == b"!", "same size and date but other content: refused")

    print("-- Docker, only read")
    d = hk.docker_info()
    print("      ", json.dumps({k: d[k] for k in ("installed", "running", "containers", "rows")}))
    print("      ", [(x["distro"], round(x["size"] / 1e9), x["used"] and round(x["used"] / 1e9)) for x in d["disks"]])
    ok(all("volume" not in " ".join(v) and "container" not in " ".join(v) and "system" not in " ".join(v) for v in hk.PRUNE.values()), "volumes and containers are never deleted")
    ok("readonly" in hk.shrink_plan("x") and "clean" not in hk.shrink_plan("x"), "the virtual disk is attached read-only")
    ok(hk._bytes("40.96GB (63%)") == 40960000000 and hk._bytes("337.2MB") == 337200000 and hk._bytes("0B") == 0, "sizes from Docker")
    try:
        hk.shrink(r"C:\Windows\notadisk.vhdx")
        ok(False, "foreign disk")
    except RuntimeError:
        ok(True, "a foreign virtual disk is refused")

    print("-- web interface")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(c.make_router(lambda: "en"))
    app.include_router(hk.make_router())
    w, h, P = TestClient(app, raise_server_exceptions=False), {"host": "127.0.0.1:7890", "x-wissen": "1"}, "/api/clean/"
    ok(w.post(P + "docker/prune", json={"what": "cache"}, headers={"host": "127.0.0.1:7890"}).status_code == 403, "missing header refused")
    for path, body in (("move", {"ids": [1], "target": "C:\\"}), ("move", {"ids": [1], "target": str(DISK)}), ("move/back", {"to": "C:\\Windows"}), ("share", {}),
                       ("docker/prune", {"what": "volumes"}), ("docker/shrink", {"path": "C:\\x.vhdx"}), ("docker/shrink", {})):
        s = w.post(P + path, json=body, headers=h).status_code
        ok(s == 400, f"bad input {path} {body} -> {s}")
finally:
    for j in (BASE / "m/src/link",):
        if os.path.lexists(j):
            os.rmdir(j)
    shutil.rmtree(c.lp(str(BASE)), onexc=c._writable)
    print("test folder removed:", not BASE.exists())
print(f"\n{passed} passed, {len(failed)} failed")
for f in failed:
    print("  FAIL", f)
sys.exit(bool(failed))
