"""LinArt Wissen - cleanup, second part: what the disk scan of cleaner.py finds beyond junk and duplicates.

 - builds: node_modules, venv, build, dist ... of code projects, only if they can be made again;
 - growth: which folders grew since an earlier scan;
 - models: LM Studio models with the date they were last loaded;
 - move:   large folders to another drive, every file is read back and compared before the source is deleted;
 - share:  identical AI model files become one file on the disk (hard links), all programs keep working;
 - docker: preview, build cache, unused old images, and shrinking of the virtual disk.
The safety rules of cleaner.py apply here too. Docker volumes and containers are never deleted.
"""
from __future__ import annotations

import ctypes
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import winreg
from ctypes import wintypes

from fastapi import APIRouter, Body, Depends, HTTPException

import cleaner as c
from cleaner import DAY, GB, HOME, ITEMS, JOB, LOCAL, MB, NO_WINDOW, RESULT, add_item, day, inside, lp, norm, protection


def run(*cmd, timeout=60, cwd=None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, cwd=cwd)
        out = r.stdout + r.stderr
        return r.returncode, (out.decode("utf-16-le", "replace") if out[1:2] == b"\0" else out.decode("utf-8", "replace"))
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


# ---------------------------------------------------------------- builds of code projects
# folder name -> files next to it that prove it can be made again
MARKS = {"node_modules": ["package.json"], "target": ["cargo.toml"], ".pio": ["platformio.ini"], ".next": ["package.json"],
         ".dart_tool": ["pubspec.yaml"], "obj": [".csproj"], "dist": ["package.json", ".spec", "pyproject.toml", "setup.py"],
         "build": ["build.gradle", "build.gradle.kts", "package.json", "cmakelists.txt", ".spec", "pyproject.toml", "setup.py", "pubspec.yaml"]}
SURE = {"node_modules", "target", ".pio", ".next", ".dart_tool", "obj"}      # never holds anything made by hand
RELEASE = re.compile(r"(setup|install).*\.exe$|\.(msi|msix|apk|aab|ipa|dmg|iso|img|uf2)$", re.I)


def is_build_name(name: str) -> bool:
    n = name.lower()
    return n in MARKS or n in ("venv", ".venv") or n.endswith("-venv") or n.startswith("build_")


def busy_paths() -> list[str]:
    """Programs that run now or start with Windows, incl. the scripts in their command line."""
    out = [p["path"] for p in c.running_programs()]
    for r in c.autostart():
        out += [r["exe"]] + re.findall(r'[a-z]:\\[^"<>|*?]+', r["command"], re.I)
    return [norm(p) for p in out if re.match(r"^[a-z]:\\", p or "", re.I)]


def tracked(folder: str):
    """True: files in it belong to the git project; False: git does not know it; None: not a git project."""
    d = os.path.dirname(folder)
    while not os.path.exists(os.path.join(d, ".git")):
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up
    code, out = run("git", "-c", "safe.directory=*", "-C", os.path.dirname(folder), "ls-files", "--", os.path.basename(folder), timeout=30)
    return True if code else bool(out.strip())


def check_build(n, busy: list[str]) -> dict | None:
    """level: safe = can be made again; careful = goes to the recycle bin and is never preselected; None = not a build."""
    name, parent = os.path.basename(n.path).lower(), os.path.dirname(n.path)
    if protection(n.path) or re.search(r"\\(src|assets)\\", n.path, re.I):      # shipped with the program
        return None
    try:
        near = [x.lower() for x in os.listdir(lp(parent))]
    except OSError:
        return None
    venv = os.path.exists(os.path.join(n.path, "pyvenv.cfg"))
    marks = MARKS.get("build" if name.startswith("build_") else name, [])
    if venv:
        good, kind = any(x.startswith("requirements") or x == "pyproject.toml" for x in near), "venv"
    elif any(x == m or (m.startswith(".") and x.endswith(m)) for m in marks for x in near):
        good, kind = True, name if name in SURE else "build"
    else:
        return None
    git = tracked(n.path)
    if git:
        return None                     # part of the source code
    notes = []
    if any(inside(b, n.path) for b in busy):
        notes.append("running")
    if kind == "venv":
        notes.append("venv")            # programs may be started from it
    if kind == "build" and git is None:
        notes.append("nogit")
    if kind == "build":
        for root, dirs, files in os.walk(lp(n.path)):
            if any(RELEASE.search(f) for f in files):
                notes.append("release")
                break
            if root.count("\\") - lp(n.path).count("\\") >= 3:
                dirs[:] = []
    return {"kind": kind, "level": "safe" if good and not notes else "careful", "notes": notes}


def find_builds(nodes: list) -> list[dict]:
    JOB.update(phase="builds", current="")
    nodes = sorted({n.path: n for n in nodes}.values(), key=lambda n: len(n.path))
    out, seen, busy = [], set(), busy_paths()
    c.drop_items("build")
    for n in nodes:
        up = os.path.dirname(n.path)
        while up not in seen and up != os.path.dirname(up):
            up = os.path.dirname(up)
        if up in seen:                  # node_modules inside of build is part of it, not one more
            continue
        b = check_build(n, busy)
        if not b:
            continue
        lock = "running" if "running" in b["notes"] else ""
        i = add_item("build" if b["level"] == "safe" else "folder", path=n.path, size=n.size, changed=n.changed, lock=lock, tab="builds")
        out.append({"id": i, "path": n.path, "size": n.size, "files": n.files, "changed": day(n.changed), "lock": lock,
                    "old": time.time() - n.changed > 14 * DAY, **b})
        seen.add(n.path)
    return sorted(out, key=lambda x: -x["size"])


# ---------------------------------------------------------------- growth since an earlier scan
def flat(n, out: dict, depth: int = 0) -> dict:
    out[n.path] = n.size
    if depth < 7:
        for k in n.kids:
            flat(k, out, depth + 1)
    return out


def growth(old: dict, new: dict, least: int = GB // 2) -> list[dict]:
    """The deepest folders that explain the change."""
    kids: dict = {}
    for p in set(old) | set(new):
        kids.setdefault(os.path.dirname(p), []).append(p)
    d = {p: new.get(p, 0) - old.get(p, 0) for p in set(old) | set(new)}
    out = []

    def go(p):
        sub = [k for k in kids.get(p, []) if k != p and abs(d[k]) >= least]
        rest = d[p] - sum(d[k] for k in sub)
        for k in sub:
            go(k)
        if abs(rest) >= least:
            out.append({"path": p, "delta": rest, "size": new.get(p, 0), "new": p not in old, "gone": p not in new})
    for p in [p for p in d if os.path.dirname(p) == p]:
        go(p)
    return sorted(out, key=lambda x: -abs(x["delta"]))[:40]


def remember(roots: list) -> dict | None:
    """Compares with the scan of about a week ago, then stores this one. One scan per day is kept, for 60 days."""
    f, now, new = c.DATA / "history.json", time.time(), {}
    for r in roots:
        flat(r, new)
    try:
        hist = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = []
    today = day(now)
    past = [h for h in hist if day(h["t"]) != today]
    res = None
    if past:
        base = next((h for h in reversed(past) if now - h["t"] >= 6 * DAY), past[0])
        res = {"since": day(base["t"]), "rows": growth(base["sizes"], new)}
    hist = [h for h in past if now - h["t"] < 60 * DAY] + [{"t": now, "sizes": new}]
    f.write_text(json.dumps(hist), encoding="utf-8")
    return res


# ---------------------------------------------------------------- LM Studio models
def lm_folder() -> str:
    base = os.path.join(HOME, ".lmstudio")
    try:
        p = json.loads(open(os.path.join(base, "settings.json"), encoding="utf-8").read()).get("downloadsFolder")
        if p and os.path.isdir(p):
            return p
    except (OSError, ValueError, AttributeError):
        pass
    return os.path.join(base, "models")


def _short(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"-?gguf$", "", s.lower().split("/")[-1]))


def lm_loaded() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:1234/api/v0/models", timeout=3) as r:
            return [_short(m["id"]) for m in json.loads(r.read())["data"] if m.get("state") == "loaded"]
    except Exception:
        return []


def lm_models() -> dict:
    root, used = lm_folder(), {}
    try:
        data = json.loads(open(os.path.join(HOME, ".lmstudio", ".internal", "model-data.json"), encoding="utf-8").read())["json"]
        used = {k: (v.get("lastLoadedTimestamp") or 0) / 1000 for k, v in data}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    loaded, out = lm_loaded(), []
    c.drop_items("model")
    for d in glob.glob(os.path.join(root, "*", "*")):
        if not os.path.isdir(d):
            continue
        n, key = c.Scanner(report=False).walk(d, False), "/".join(d.split("\\")[-2:])
        s = _short(key)
        last = max([t for k, t in used.items() if k.startswith(key + "/") or (k.count("/") == 1 and s.startswith(_short(k)))], default=0)
        lock = "running" if any(s.startswith(x) or x.startswith(s) for x in loaded) else ""
        if n.size:
            out.append({"id": add_item("model", path=d, size=n.size, changed=n.changed, lock=lock), "path": d, "name": key, "size": n.size,
                        "used": day(last), "days": int((time.time() - last) / DAY) if last else None, "lock": lock})
    return {"folder": root, "models": sorted(out, key=lambda x: (-(x["days"] if x["days"] is not None else 9999), -x["size"]))}


def model_allowed(path: str) -> bool:
    """Exactly one model folder: <models>\\publisher\\model, and not in memory."""
    root = norm(lm_folder())
    n = norm(path)
    return n.startswith(root + "\\") and n[len(root) + 1:].count("\\") == 1 and not any(
        _short(path.replace("\\", "/")).startswith(x) or x.startswith(_short(path.replace("\\", "/"))) for x in lm_loaded())


# ---------------------------------------------------------------- move to another drive
ARCHIVE = "LinArt Wissen Archiv"


def drives() -> list[dict]:
    k, out = ctypes.windll.kernel32, []
    system = os.path.splitdrive(c.WINDIR)[0].upper()
    for i in range(26):
        d = chr(65 + i) + ":\\"
        if k.GetDriveTypeW(d) not in (2, 3) or d[:2] == system:
            continue
        name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(d, name, 261, None, None, None, fs, 261):
            continue                    # empty card reader
        try:
            u = shutil.disk_usage(d)
        except OSError:
            continue
        out.append({"drive": d, "name": name.value, "fs": fs.value, "free": u.free, "total": u.total})
    return out


def moved_list() -> list[dict]:
    try:
        return json.loads((c.DATA / "moved.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_moved(rows: list) -> None:
    (c.DATA / "moved.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


class Refused(Exception):
    pass


def _listing(src: str) -> tuple[list[str], list[tuple[str, int, int]]]:
    """Relative folders and files. Links are refused: a copy of a link would not be the same."""
    if os.path.isfile(lp(src)):
        st = os.stat(lp(src))
        return [], [("", st.st_size, st.st_mtime_ns)]
    dirs, files, stack = [""], [], [""]
    while stack:
        rel = stack.pop()
        with os.scandir(lp(os.path.join(src, rel))) as it:
            for e in it:
                r = os.path.join(rel, e.name)
                if e.is_symlink() or e.is_junction():
                    raise Refused("links")
                st = e.stat(follow_symlinks=False)
                if e.is_dir(follow_symlinks=False):
                    dirs.append(r)
                    stack.append(r)
                elif st.st_file_attributes & c.CLOUD:
                    raise Refused("cloud")
                else:
                    files.append((r, st.st_size, st.st_mtime_ns))
    return dirs, files


def _copy(a: str, b: str) -> None:
    """Copies, writes through to the disk, reads the copy back and compares."""
    h1, h2 = hashlib.blake2b(), hashlib.blake2b()
    with c.open_quietly(a) as f, open(lp(b), "wb") as g:
        while x := f.read(4 * MB):
            if c._cancel.is_set():
                raise c.Cancelled
            h1.update(x)
            g.write(x)
            JOB["done"] += len(x)
        g.flush()
        os.fsync(g.fileno())
    with open(lp(b), "rb") as g:
        while x := g.read(4 * MB):
            if c._cancel.is_set():
                raise c.Cancelled
            h2.update(x)
    if h1.digest() != h2.digest():
        raise Refused("damaged")
    shutil.copystat(lp(a), lp(b))


def transfer(src: str, dst: str) -> int:
    """Moves src to dst. The source is deleted only after every copied file was compared; on any trouble it stays as it was."""
    if os.path.lexists(lp(dst)):
        raise Refused("exists")
    part = dst + ".wissen-part"
    dirs, files = _listing(src)
    size = sum(s for _, s, _ in files)
    drive = os.path.splitdrive(os.path.abspath(dst))[0] + "\\"
    if shutil.disk_usage(drive).free < size + 200 * MB:
        raise Refused("nospace")
    fs = ctypes.create_unicode_buffer(261)
    ctypes.windll.kernel32.GetVolumeInformationW(drive, None, 0, None, None, None, fs, 261)
    if fs.value.upper() == "FAT32" and any(s >= 4 * GB for _, s, _ in files):
        raise Refused("fat32")
    probe = src + ".wissen-test"        # is a program using it?
    try:
        os.rename(lp(src), lp(probe))
        os.rename(lp(probe), lp(src))
    except OSError:
        if not os.path.lexists(lp(src)) and os.path.lexists(lp(probe)):
            os.rename(lp(probe), lp(src))
        raise Refused("inuse")
    try:
        if os.path.lexists(lp(part)):   # left over from an interrupted move
            c.delete_cache_entry(part)
        os.makedirs(lp(os.path.dirname(dst)), exist_ok=True)
        for d in dirs:
            os.makedirs(lp(os.path.join(part, d) if d else part), exist_ok=True)
        for rel, *_ in files:
            JOB["current"] = os.path.join(src, rel) if rel else src
            _copy(os.path.join(src, rel) if rel else src, os.path.join(part, rel) if rel else part)
        if sorted(_listing(src)[1]) != sorted(files):       # somebody wrote into it while it was copied
            raise Refused("changed")
        os.rename(lp(part), lp(dst))
    except BaseException:
        if os.path.lexists(lp(part)):
            shutil.rmtree(lp(part), onexc=c._writable) if os.path.isdir(lp(part)) else os.remove(lp(part))
        raise
    if not c.delete_cache_entry(src):
        if os.path.lexists(lp(src)):    # got busy in the meantime: the source is complete, so the copy goes
            c.delete_cache_entry(dst)
            raise Refused("inuse")
    return size


def move_items(ids: list[int], target: str) -> None:
    rep = {"moved": 0, "freed": 0, "binned": 0, "deleted": 0, "skipped": []}
    RESULT["report"] = rep
    todo = [(i, ITEMS[i]) for i in ids if i in ITEMS and "path" in ITEMS[i]]
    JOB.update(phase="move", done=0, total=sum(v["size"] for _, v in todo))
    try:
        for i, v in todo:
            p = v["path"]
            try:
                if protection(p):
                    raise Refused("protected")
                n = c.Scanner(report=False).walk(p, False) if os.path.isdir(lp(p)) else None
                if n and n.changed > v.get("changed", 9e12) + 1:
                    raise Refused("changed")
                drive, tail = os.path.splitdrive(os.path.abspath(p))
                dst = os.path.join(target, ARCHIVE, drive[0], tail.strip("\\"))
                size = transfer(p, dst)
            except Refused as e:
                rep["skipped"].append({"path": p, "why": str(e)})
                continue
            except OSError as e:
                rep["skipped"].append({"path": p, "why": "inuse", "detail": str(e)})
                continue
            rep["moved"] += size
            rep["deleted"] += 1
            c.log("moved", f"{p} -> {dst}", size)
            _save_moved(moved_list() + [{"from": p, "to": dst, "size": size, "at": time.strftime("%Y-%m-%d %H:%M")}])
            ITEMS.pop(i, None)
    finally:
        c._forget_deleted()


def move_back(to: str) -> None:
    rep = {"moved": 0, "freed": 0, "binned": 0, "deleted": 0, "skipped": []}
    RESULT["report"] = rep
    row = next((r for r in moved_list() if r["to"] == to), None)
    if not row:
        return
    JOB.update(phase="move", done=0, total=row["size"])
    try:
        rep["moved"] = transfer(row["to"], row["from"])
        _save_moved([r for r in moved_list() if r["to"] != to])
        c.log("moved back", row["from"], row["size"])
    except (Refused, OSError) as e:
        rep["skipped"].append({"path": row["to"], "why": str(e) if isinstance(e, Refused) else "inuse"})


# ---------------------------------------------------------------- one copy for all programs
SHARED = {".safetensors", ".gguf", ".onnx", ".pt", ".pth", ".ckpt", ".bin", ".tflite", ".nemo"}


def shareable(path: str) -> bool:
    """Only AI models: programs read them and never write into them. A shared file is changed for all at once."""
    low = path.lower()
    return (os.path.splitext(low)[1] in SHARED and protection(path) not in ("system", "program", "own")
            and "\\onedrive" not in low and "\\nextcloud" not in low)


def share_items(ids: list[int]) -> None:
    rep = {"freed": 0, "binned": 0, "deleted": 0, "shared": 0, "skipped": []}
    RESULT["report"] = rep
    todo = [(i, ITEMS[i]) for i in ids if ITEMS.get(i, {}).get("kind") == "dup"]
    JOB.update(phase="share", done=0, total=sum(v["size"] for _, v in todo))
    chosen = {i for i, _ in todo}
    try:
        for i, v in todo:
            p = v["path"]
            JOB["current"] = p
            keep = next((o for k, o in ITEMS.items() if o["kind"] == "dup" and o["group"] == v["group"] and k not in chosen
                         and os.path.splitdrive(o["path"])[0].lower() == os.path.splitdrive(p)[0].lower()), None)
            tmp = p + ".wissen-link"
            try:
                if not keep or not shareable(p):
                    raise Refused("protected")
                for o in (v, keep):
                    st = os.stat(lp(o["path"]))
                    if st.st_size != o["size"] or st.st_mtime_ns != o["mtime_ns"]:
                        raise Refused("changed")
                with c.open_quietly(p) as f, c.open_quietly(keep["path"]) as g:      # byte by byte, not only by checksum
                    while True:
                        if c._cancel.is_set():
                            raise c.Cancelled
                        x, y = f.read(4 * MB), g.read(4 * MB)
                        if x != y:
                            raise Refused("changed")
                        if not x:
                            break
                        JOB["done"] += len(x)
                os.link(lp(keep["path"]), lp(tmp))
                try:
                    os.replace(lp(tmp), lp(p))      # in one step: the file is never missing
                except OSError:
                    os.remove(lp(tmp))
                    raise
            except Refused as e:
                rep["skipped"].append({"path": p, "why": str(e)})
                continue
            except OSError:
                rep["skipped"].append({"path": p, "why": "inuse"})
                continue
            rep["freed"] += v["size"]
            rep["shared"] += 1
            c.log("shared", f"{p} = {keep['path']}", v["size"])
            ITEMS.pop(i, None)
    finally:
        c._forget_deleted()


# ---------------------------------------------------------------- Docker
PRUNE = {"cache": ["builder", "prune", "-a", "-f"], "dangling": ["image", "prune", "-f"],
         "images": ["image", "prune", "-a", "-f", "--filter", "until=720h"]}


def _bytes(s: str) -> int:
    m = re.match(r"([\d.]+)\s*([kKMGT]?)i?B", s or "")
    return int(float(m.group(1)) * {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)]) if m else 0


def distro_of(vhdx: str) -> str:
    """Name of the WSL system that lives in this virtual disk."""
    if inside(vhdx, os.path.join(LOCAL, "Docker")):
        return "docker-desktop"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                with winreg.OpenKey(k, winreg.EnumKey(k, i)) as x:
                    v = c._values(x)
                    if norm(v.get("BasePath", "").replace("\\\\?\\", "")) == norm(os.path.dirname(vhdx)):
                        return v["DistributionName"]
    except OSError:
        pass
    return ""


def docker_info() -> dict:
    disks = c.virtual_disks()
    out = {"disks": [{**d, "distro": distro_of(d["path"]), "used": None} for d in disks if d["size"] > GB], "installed": bool(shutil.which("docker")),
           "running": False, "rows": [], "containers": 0}
    if not out["installed"]:
        return out
    code, txt = run("docker", "system", "df", "--format", "json", timeout=90)
    if code:
        return out
    out["running"] = True
    for line in txt.splitlines():
        try:
            r = json.loads(line)
            out["rows"].append({"type": r["Type"], "size": _bytes(r["Size"]), "free": _bytes(r["Reclaimable"]), "n": r["TotalCount"], "active": r["Active"]})
        except (ValueError, KeyError):
            pass
    out["containers"] = len(run("docker", "ps", "-q")[1].split())
    code, txt = run("wsl", "-d", "docker-desktop", "df", "-k", timeout=30)
    for line in txt.splitlines():
        p = line.split()
        if len(p) >= 6 and p[-1].endswith("docker-desktop-disk"):
            for d in out["disks"]:
                if d["path"].lower().endswith("docker_data.vhdx"):
                    d["used"] = int(p[-4]) * 1024
    return out


def docker_prune(what: str) -> None:
    JOB.update(phase="docker", current="docker " + " ".join(PRUNE[what]))
    before = sum(r["size"] for r in docker_info()["rows"])
    code, txt = run("docker", *PRUNE[what], timeout=3600)
    if code:
        raise RuntimeError(txt.strip()[-300:])
    after = sum(r["size"] for r in docker_info()["rows"])
    c.log("docker", " ".join(PRUNE[what]), max(0, before - after))
    RESULT["report"] = {"inside": max(0, before - after), "freed": 0, "binned": 0, "skipped": []}


def shrink_plan(path: str) -> str:
    """Text for diskpart. The disk is attached read-only: its content is not changed."""
    return f'select vdisk file="{path}"\r\nattach vdisk readonly\r\ncompact vdisk\r\ndetach vdisk\r\nexit\r\n'


def shrink(path: str) -> None:
    """Gives empty space inside of a Docker/WSL disk back to Windows. Stops Docker and WSL, Windows asks for administrator rights."""
    if norm(path) not in {norm(d["path"]) for d in c.virtual_disks()}:
        raise RuntimeError("unknown disk")
    name, size = distro_of(path), c.disk_size(path, os.path.getsize(path))
    docker = shutil.which("docker") and run("docker", "info", timeout=30)[0] == 0
    was = run("docker", "ps", "-q")[1].split() if docker else []
    JOB.update(phase="shrink1", current=path)
    if name:                            # tell the virtual disk which blocks are empty
        run("wsl", "-d", name, "-u", "root", "sh", "-c", "fstrim -av || fstrim -v /", timeout=900)
    JOB["phase"] = "shrink2"
    try:
        if docker:
            run("docker", "desktop", "stop", timeout=180)
        run("wsl", "--shutdown", timeout=120)
        time.sleep(5)
        plan = c.DATA / "shrink.txt"
        plan.write_text(shrink_plan(path), encoding="mbcs", errors="strict")
        JOB["phase"] = "shrink3"
        r = c.ps_json("try{$p=Start-Process diskpart.exe -ArgumentList '/s','\"" + str(plan).replace("'", "''") + "\"' -Verb RunAs -WindowStyle Hidden "
                      "-Wait -PassThru -ErrorAction Stop;@{code=$p.ExitCode}|ConvertTo-Json}catch{@{code=-1}|ConvertTo-Json}", 7200)
        plan.unlink(missing_ok=True)
        if not r or r[0]["code"] != 0:
            raise RuntimeError("diskpart")
    finally:
        if docker:
            JOB["phase"] = "shrink4"
            run("docker", "desktop", "start", timeout=300)
            for _ in range(60):
                if run("docker", "info", timeout=20)[0] == 0:
                    break
                time.sleep(3)
            if was:                     # the same containers as before
                run("docker", "start", *was, timeout=300)
    now = c.disk_size(path, os.path.getsize(path))
    c.log("shrunk", path, size - now)
    RESULT["report"] = {"freed": max(0, size - now), "binned": 0, "skipped": []}


c.HOOKS.update(builds=find_builds, growth=remember, is_build=is_build_name, model_ok=model_allowed, shareable=shareable)


# ---------------------------------------------------------------- HTTP
def make_router():
    r = APIRouter(prefix="/api/clean", dependencies=[Depends(c.local_only)])

    def start(name, fn):
        if not c.start_job(name, fn):
            raise HTTPException(409, "busy")
        return {"ok": True}

    @r.get("/models")
    def models():
        return lm_models()

    @r.get("/drives")
    def api_drives():
        return {"drives": drives(), "moved": [{**m, "here": os.path.lexists(lp(m["to"]))} for m in moved_list()]}

    @r.post("/move")
    def move(body: dict = Body(...)):
        ids, target = c.ints(body.get("ids")), str(body.get("target", ""))
        if not ids or target not in {d["drive"] for d in drives()}:
            raise HTTPException(400, "input")
        return start("move", lambda: move_items(ids, target))

    @r.post("/move/back")
    def back(body: dict = Body(...)):
        to = str(body.get("to", ""))
        if to not in {m["to"] for m in moved_list()}:
            raise HTTPException(400, "input")
        return start("move", lambda: move_back(to))

    @r.post("/share")
    def share(body: dict = Body(...)):
        ids = c.ints(body.get("ids"))
        if not ids:
            raise HTTPException(400, "input")
        return start("share", lambda: share_items(ids))

    @r.get("/docker")
    def docker():
        return docker_info()

    @r.post("/docker/prune")
    def prune(body: dict = Body(...)):
        what = body.get("what")
        if what not in PRUNE:
            raise HTTPException(400, "input")
        return start("docker", lambda: docker_prune(what))

    @r.post("/docker/shrink")
    def api_shrink(body: dict = Body(...)):
        path = str(body.get("path", ""))
        if norm(path or "x") not in {norm(d["path"]) for d in c.virtual_disks()}:
            raise HTTPException(400, "input")
        return start("docker", lambda: shrink(path))

    return r
