"""LinArt Wissen - ask your own documents, fully local.

Index: PDF/DOCX/TXT/MD/HTML/CSV from configured folders -> chunks with page numbers.
Search: hybrid = semantic (bge-m3 on the GPU, multilingual RU/DE/EN) + keyword (BM25,
for exact terms like register numbers, part numbers), fused with reciprocal rank fusion.
Answer: local LLM in LM Studio, only from the found passages, with [n] citations.
Run: start_wissen.bat -> http://127.0.0.1:7890
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from typing import Optional

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "1.2.3"
FROZEN = bool(getattr(sys, "frozen", False))          # running as the installed LinArtWissen.exe
APP = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", APP))             # static files
if os.environ.get("WISSEN_DATA"):
    DATA = Path(os.environ["WISSEN_DATA"])
elif FROZEN:
    DATA = Path(os.environ["LOCALAPPDATA"]) / "LinArt Wissen"
else:
    DATA = APP / "data"
DATA.mkdir(parents=True, exist_ok=True)
CFG_FILE = DATA / "config.json"


def first_folder() -> str:
    """The folder chosen in the installer, else Documents."""
    try:
        f = (DATA / "first_folder.txt").read_text(encoding="utf-8-sig").strip()
        if f:
            Path(f).mkdir(parents=True, exist_ok=True)
            return f
    except OSError:
        pass
    return str(Path.home() / "Documents")


DEFAULT_CFG = {
    "folders": [first_folder()],
    "extensions": [".pdf", ".docx", ".txt", ".md", ".html", ".htm", ".csv"],
    "llm_url": "http://127.0.0.1:1234/v1",
    "llm_model": "qwen/qwen3-vl-30b",
    "embed_model": "",      # empty = models/bge-m3 (PyTorch, GPU) or models/bge-m3-onnx (CPU)
    "top_k": 8,
    "files": [],            # single files added besides the folders
    "min_semantic": 0.4,    # passages less similar than this are not shown
    "rescan_minutes": 10,
    "lang": "",             # window language: en, de, ru; empty = language of Windows / the browser
}
if not FROZEN:   # AMD GPU kernel cache for the PyTorch variant
    _mi = APP / ".miopen"
    _mi.mkdir(exist_ok=True)
    os.environ.setdefault("MIOPEN_USER_DB_PATH", str(_mi))
    os.environ.setdefault("MIOPEN_CUSTOM_CACHE_DIR", str(_mi))


def load_cfg() -> dict:
    c = dict(DEFAULT_CFG)
    try:
        c.update(json.loads(CFG_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return c


def save_cfg(c: dict) -> None:
    CFG_FILE.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")


CFG = load_cfg()
save_cfg(CFG)

os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")    # numpy reserves memory per thread: 800 MB on a 32-thread CPU
import numpy as np  # noqa: E402

# ---------------------------------------------------------------- DB
DB = DATA / "index.db"
_db_lock = threading.Lock()


def db():
    c = sqlite3.connect(DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, path TEXT UNIQUE, mtime REAL, size INTEGER,
        pages INTEGER, chunks INTEGER, scanned_pages INTEGER, indexed_at TEXT, error TEXT);
    CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, doc_id INTEGER, page INTEGER, text TEXT, emb BLOB);
    CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
    """)

# ---------------------------------------------------------------- text extraction
def extract_pages(p: Path) -> list[tuple[Optional[int], str]]:
    suf = p.suffix.lower()
    if suf == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(p))
        return [(i + 1, pdf[i].get_textpage().get_text_range()) for i in range(len(pdf))]
    if suf == ".docx":
        import docx
        d = docx.Document(str(p))
        parts = [para.text for para in d.paragraphs]
        for t in d.tables:
            for r in t.rows:
                parts.append(" | ".join(c.text for c in r.cells))
        return [(None, "\n".join(parts))]
    if suf in (".html", ".htm"):
        from bs4 import BeautifulSoup
        return [(None, BeautifulSoup(p.read_text(encoding="utf-8", errors="replace"), "html.parser").get_text("\n"))]
    return [(None, p.read_text(encoding="utf-8", errors="replace"))]


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= size:
        return [text] if len(text) > 20 else []
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):   # cut at a sentence / line end if possible
            k = max(text.rfind(". ", i + size // 2, j), text.rfind("\n", i + size // 2, j))
            if k > 0:
                j = k + 1
        piece = text[i:j].strip()
        if len(piece) > 20:
            out.append(piece)
        if j >= len(text):
            break
        i = max(j - overlap, i + 1)
    return out


# ---------------------------------------------------------------- embeddings
_embedder = None
_emb_lock = threading.Lock()


def embed_dir() -> Path:
    p = CFG.get("embed_model")
    if p and Path(p).is_dir():
        return Path(p)
    for name in ("bge-m3", "bge-m3-onnx"):
        if (APP / "models" / name).is_dir():
            return APP / "models" / name
    raise FileNotFoundError("embedding model not found in " + str(APP / "models"))


class OnnxEmbedder:
    """bge-m3 as int8 ONNX on the CPU: no PyTorch, runs on any PC."""

    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        o = ort.SessionOptions()
        o.intra_op_num_threads = max(1, (os.cpu_count() or 4) // 2)
        o.enable_cpu_mem_arena = False      # give the memory back after a batch
        self.s = ort.InferenceSession(str(folder / "model.onnx"), o, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.s.get_inputs()}
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(1024)
        self.tok.enable_padding(pad_id=1, pad_token="<pad>")

    def encode(self, texts, batch_size=8, **_):
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))   # similar lengths together = less padding
        out = np.zeros((len(texts), 1024), np.float32)
        for a in range(0, len(order), batch_size):
            part = order[a:a + batch_size]
            enc = self.tok.encode_batch([texts[i] for i in part])
            feed = {"input_ids": np.array([e.ids for e in enc], np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], np.int64)}
            v = self.s.run(None, {k: x for k, x in feed.items() if k in self.inputs})[0]
            v = v[:, 0] if v.ndim == 3 else v        # CLS token
            out[part] = v / np.linalg.norm(v, axis=1, keepdims=True)
        return out


def check_embedding_model() -> None:
    """Vectors of different models cannot be mixed: a changed model means a fresh index."""
    tag = embed_dir().name
    with _db_lock, db() as c:
        r = c.execute("SELECT value FROM meta WHERE key='embedder'").fetchone()
        old = r["value"] if r else "bge-m3"
        if old != tag:
            c.execute("DELETE FROM chunks")
            c.execute("DELETE FROM docs")
        c.execute("INSERT OR REPLACE INTO meta VALUES('embedder', ?)", (tag,))


def embedder():
    global _embedder
    with _emb_lock:
        if _embedder is None and (embed_dir() / "model.onnx").exists():
            _embedder = OnnxEmbedder(embed_dir())
            print("[wissen] embedder ready on cpu (onnx)", flush=True)
        if _embedder is None:
            import torch
            from sentence_transformers import SentenceTransformer
            dev = "cuda" if torch.cuda.is_available() else "cpu"
            m = SentenceTransformer(str(embed_dir()), device=dev)
            if dev == "cuda":
                m = m.half()
            _embedder = m
            print(f"[wissen] embedder ready on {dev}", flush=True)
        return _embedder


def embed(texts: list[str]) -> np.ndarray:
    m = embedder()
    v = m.encode(texts, batch_size=16, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
    return v.astype(np.float16)


# ---------------------------------------------------------------- in-memory search index
IDX = {"ids": np.zeros(0, int), "emb": np.zeros((0, 1024), np.float16), "bm25": None, "tok": [],
       "meta": {}, "version": 0}
_idx_lock = threading.Lock()
TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)   # Pump_Manual_V1 -> pump, manual, v1


def tokenize(s: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(s)]


def rebuild_memory_index() -> None:
    from rank_bm25 import BM25Okapi
    with db() as c:
        rows = c.execute("SELECT chunks.id, chunks.doc_id, chunks.page, chunks.text, chunks.emb, docs.path "
                         "FROM chunks JOIN docs ON docs.id = chunks.doc_id ORDER BY chunks.id").fetchall()
    ids = np.array([r["id"] for r in rows], int)
    emb = np.stack([np.frombuffer(r["emb"], np.float16) for r in rows]) if rows else np.zeros((0, 1024), np.float16)
    toks = [tokenize(r["text"]) for r in rows]
    meta = {r["id"]: {"doc_id": r["doc_id"], "page": r["page"], "text": r["text"], "path": r["path"]} for r in rows}
    with _idx_lock:
        IDX.update(ids=ids, emb=emb, tok=toks, meta=meta, bm25=BM25Okapi(toks) if toks else None,
                   version=IDX["version"] + 1)
    print(f"[wissen] memory index: {len(ids)} chunks", flush=True)


# ---------------------------------------------------------------- indexer
STATE = {"indexing": False, "current": None, "done": 0, "total": 0, "last_scan": None, "errors": 0}


def scan_files() -> list[Path]:
    exts = set(e.lower() for e in CFG["extensions"])
    files = []
    for f in CFG["folders"]:
        root = Path(f)
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file() and p.suffix.lower() in exts and not p.name.startswith("~$"):
                files.append(p)
    seen = {str(p).lower() for p in files}
    for f in CFG.get("files", []):
        p = Path(f)
        if p.is_file() and str(p).lower() not in seen:
            files.append(p)
    return files


def index_all() -> None:
    if STATE["indexing"]:
        return
    STATE.update(indexing=True, done=0, errors=0)
    try:
        files = scan_files()
        paths = {str(p) for p in files}
        with db() as c:
            known = {r["path"]: r for r in c.execute("SELECT * FROM docs")}
        todo = [p for p in files if str(p) not in known
                or abs(known[str(p)]["mtime"] - p.stat().st_mtime) > 1 or known[str(p)]["size"] != p.stat().st_size]
        removed = [k for k in known if k not in paths]
        STATE["total"] = len(todo)
        with _db_lock, db() as c:
            for k in removed:
                did = known[k]["id"]
                c.execute("DELETE FROM chunks WHERE doc_id=?", (did,))
                c.execute("DELETE FROM docs WHERE id=?", (did,))
        for p in todo:
            STATE["current"] = p.name
            try:
                pages = extract_pages(p)
                pieces, scanned = [], 0
                for page, text in pages:
                    if page is not None and len(text.strip()) < 30:
                        scanned += 1
                        continue
                    for ch in chunk_text(text):
                        pieces.append((page, f"[{p.stem}{f', S. {page}' if page else ''}]\n{ch}"))
                vecs = embed([t for _, t in pieces]) if pieces else np.zeros((0, 1024), np.float16)
                st = p.stat()
                with _db_lock, db() as c:
                    old = c.execute("SELECT id FROM docs WHERE path=?", (str(p),)).fetchone()
                    if old:
                        c.execute("DELETE FROM chunks WHERE doc_id=?", (old["id"],))
                        c.execute("DELETE FROM docs WHERE id=?", (old["id"],))
                    cur = c.execute("INSERT INTO docs(path,mtime,size,pages,chunks,scanned_pages,indexed_at,error) "
                                    "VALUES(?,?,?,?,?,?,?,NULL)",
                                    (str(p), st.st_mtime, st.st_size, len(pages), len(pieces), scanned,
                                     time.strftime("%Y-%m-%d %H:%M")))
                    did = cur.lastrowid
                    c.executemany("INSERT INTO chunks(doc_id,page,text,emb) VALUES(?,?,?,?)",
                                  [(did, pg, tx, v.tobytes()) for (pg, tx), v in zip(pieces, vecs)])
            except Exception as e:
                STATE["errors"] += 1
                print(f"[wissen] {p}: {e}", flush=True)
                traceback.print_exc()
                with _db_lock, db() as c:
                    st = p.stat()
                    c.execute("INSERT OR REPLACE INTO docs(path,mtime,size,pages,chunks,scanned_pages,indexed_at,error) "
                              "VALUES(?,?,?,0,0,0,?,?)", (str(p), st.st_mtime, st.st_size,
                                                          time.strftime("%Y-%m-%d %H:%M"), f"{type(e).__name__}: {e}"))
            STATE["done"] += 1
        if todo or removed or IDX["version"] == 0:
            rebuild_memory_index()
    finally:
        STATE.update(indexing=False, current=None, last_scan=time.strftime("%Y-%m-%d %H:%M:%S"))


def indexer_loop() -> None:
    check_embedding_model()
    while True:
        try:
            index_all()
        except Exception:
            traceback.print_exc()
        time.sleep(max(1, int(CFG.get("rescan_minutes", 10))) * 60)


# ---------------------------------------------------------------- question analysis
TRANSLIT_STRONG = set("""kak chto cto shto gde mne nuzen nuzhen nuzno nuzhno nuzna nado eto dlja dlya ili kakoj kakoi
kakie kakaja kakaya pokazi pokazhi najdi naidi pochemu pocemu skolko kogda esli mozno mozhno podkluchit podkljuchit
fajl fail nastroit rabotaet chem chom kakaja kto kuda otkroj pokazat""".split())
TRANSLIT_WEAK = set("no ne net na po iz pri est v s k u i ot do o file".split())
_TR = [("shch", "щ"), ("sch", "щ"), ("zh", "ж"), ("kh", "х"), ("ch", "ч"), ("sh", "ш"), ("ts", "ц"), ("ju", "ю"),
       ("yu", "ю"), ("ja", "я"), ("ya", "я"), ("jo", "ё"), ("yo", "ё"), ("a", "а"), ("b", "б"), ("c", "ц"),
       ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"), ("j", "й"), ("k", "к"), ("l", "л"),
       ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"),
       ("v", "в"), ("w", "в"), ("x", "кс"), ("y", "ы"), ("z", "з"), ("'", "ь")]


def is_translit(q: str) -> bool:
    """Russian typed in Latin letters ("mne nuzen file ...")."""
    if re.search(r"[а-яёäöüß]", q, re.I):
        return False
    w = tokenize(q)
    strong = sum(t in TRANSLIT_STRONG for t in w)
    weak = sum(t in TRANSLIT_WEAK for t in w)
    return strong >= 2 or (strong >= 1 and (weak >= 1 or len(w) <= 5))


def to_cyrillic(q: str) -> str:
    s = q.lower()
    for a, b in _TR:
        s = s.replace(a, b)
    return s


def norm_name(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


FILE_RE = re.compile(r"[\w\-.()]+\.(?:pdf|docx|txt|md|html?|csv)\b", re.I)


def named_files(q: str) -> tuple[list[int], Optional[str]]:
    """(ids of indexed documents named in the question, name of a file that is NOT indexed)."""
    nq = norm_name(q)
    mention = FILE_RE.search(q)
    with db() as c:
        rows = c.execute("SELECT id, path FROM docs").fetchall()
    ids = []
    for r in rows:
        p = Path(r["path"])
        full, stem = norm_name(p.name), norm_name(p.stem)
        if full in nq or (len(stem) >= 8 and any(ch.isdigit() or ch in "_-" for ch in p.stem) and stem in nq):
            ids.append(r["id"])
    return ids, (mention.group(0) if mention and not ids else None)


# ---------------------------------------------------------------- search + answer
def search(q: str, k: int, only_docs: Optional[list[int]] = None) -> list[dict]:
    with _idx_lock:
        ids, emb, bm, meta = IDX["ids"], IDX["emb"], IDX["bm25"], IDX["meta"]
    if not len(ids):
        return []
    variants = [q] + ([to_cyrillic(q)] if is_translit(q) else [])
    sem = (emb.astype(np.float32) @ embed(variants).astype(np.float32).T).max(axis=1)
    kw = bm.get_scores(tokenize(q)) if bm is not None else np.zeros(len(ids))
    allowed = np.ones(len(ids), bool)
    if only_docs:
        allowed = np.array([meta[int(i)]["doc_id"] in only_docs for i in ids], bool)
    score: dict[int, float] = {}
    for r, i in enumerate([i for i in np.argsort(-sem) if allowed[i]][:50]):
        score[i] = score.get(i, 0) + 1 / (60 + r)
    # only real keyword hits count: chunks without any matching word used to get points just for their position
    for r, i in enumerate([i for i in np.argsort(-kw) if allowed[i] and kw[i] > 0][:50]):
        score[i] = score.get(i, 0) + 1 / (60 + r)
    best = sorted(score, key=lambda i: -score[i])
    if not only_docs:
        floor = float(CFG.get("min_semantic", 0.4))
        best = [i for i in best if sem[i] >= floor]
    out = []
    for i in best[:k]:
        m = meta[int(ids[i])]
        out.append({"chunk_id": int(ids[i]), "doc_id": m["doc_id"], "page": m["page"], "file": Path(m["path"]).name,
                    "path": m["path"], "text": m["text"], "score": round(float(score[i]), 4),
                    "semantic": round(float(sem[i]), 3)})
    return out


# ---------------------------------------------------------------- find a file on this computer by name
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
             "system volume information", "node_modules", ".git", "venv", ".venv", "site-packages", "__pycache__",
             "recovery", "perflogs"}


def find_on_disk(name: str, limit: int = 8, budget: float = 60.0) -> dict:
    import difflib
    import string
    exts = {e.lower() for e in CFG["extensions"]}
    want = norm_name(Path(name).stem)
    words = {t for t in re.findall(r"[^\W_]+", Path(name).stem.lower()) if len(t) >= 3}
    with db() as c:
        indexed = {r["path"].lower() for r in c.execute("SELECT path FROM docs")}
    home, want_ext = str(Path.home()), Path(name).suffix.lower()
    # the user's own folder first, then every drive
    roots = [home] + [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
    t0, found, complete = time.time(), [], True
    for root in roots:
        for cur, dirs, files in os.walk(root):
            if time.time() - t0 > budget:
                complete = False
                break
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and d[0] not in ".$"
                       and (root == home or os.path.join(cur, d).lower() != home.lower())]
            for f in files:
                stem, ext = os.path.splitext(f)
                if ext.lower() not in exts or f.startswith("~$"):
                    continue
                n = norm_name(stem)
                hit = words & set(re.findall(r"[^\W_]+", stem.lower()))
                if n != want and (not hit or ext.lower() != want_ext):
                    continue
                p = os.path.join(cur, f)
                found.append({"path": p, "name": f, "exact": n == want, "hit": hit,
                              "indexed": p.lower() in indexed})
    # a rare word ("novastar") says more about the file than a common one ("service")
    freq = {w: sum(w in f["hit"] for f in found) for w in words}
    for f in found:
        sim = difflib.SequenceMatcher(None, norm_name(Path(f["name"]).stem), want).ratio()
        f["score"] = round(10.0 * f["exact"] + sum(1 / freq[w] ** 0.5 for w in f.pop("hit")) + 0.3 * sim, 3)
    found.sort(key=lambda x: (-x["score"], len(x["path"])))
    return {"files": found[:limit], "complete": complete}


SYSTEM = ("Du bist der Wissensassistent von LinArt Labs. Beantworte die Frage NUR mit den nummerierten Quellen. "
          "Zitiere jede Aussage mit [n]. Wenn die Quellen die Antwort nicht enthalten, sag das klar und rate nicht. "
          "Antworte in der Sprache der Frage (Russisch, Deutsch oder Englisch). Technische Werte (Register, "
          "Adressen, Einheiten, Grenzwerte) exakt übernehmen. Kurz und konkret.")


_DE = re.compile(r"[äöüß]|\b(der|die|das|und|ist|wie|welche[rsmn]?|wird|nicht|für|mit|ein[e]?|ich|wo|was|warum)\b", re.I)


def question_language(q: str) -> str:
    if re.search(r"[а-яё]", q, re.I):
        return "Russisch (русский язык)"
    if is_translit(q):
        return "Russisch (русский язык, kyrillische Schrift)"
    if _DE.search(q):
        return "Deutsch"
    return "Englisch (English)"


def pick_model() -> str:
    """Prefer a chat model that is already in memory, then the configured one, then any installed one."""
    want = CFG["llm_model"]
    try:
        base = CFG["llm_url"].rstrip("/").removesuffix("/v1")
        with urllib.request.urlopen(base + "/api/v0/models", timeout=3) as r:
            models = [m for m in json.loads(r.read())["data"] if m.get("type") in ("llm", "vlm")]
    except Exception:       # not LM Studio
        return want
    # small autocomplete / code models are no use for answering questions
    good = [m for m in models if not re.search(r"coder|[-_ ][0-2](\.\d+)?b\b", m["id"], re.I)] or models
    loaded = [m["id"] for m in good if m.get("state") == "loaded"]
    if want in loaded:
        return want
    if loaded:
        return loaded[0]
    ids = [m["id"] for m in good]
    return want if want in ids or not ids else ids[0]


def llm(messages: list, max_tokens: int = 3000) -> str:
    body = {"model": pick_model(), "messages": messages, "temperature": 0.2, "max_tokens": max_tokens}
    req = urllib.request.Request(CFG["llm_url"] + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.loads(r.read())["choices"][0]["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()


def answer(q: str) -> dict:
    t0 = time.time()
    lang = question_language(q)[:3]

    def say(ru: str, de: str, en: str, **extra) -> dict:
        return {"answer": {"Rus": ru, "Deu": de}.get(lang, en), "sources": [], "found": False,
                "elapsed": round(time.time() - t0, 1), **extra}

    doc_ids, missing = named_files(q)
    if missing:   # do not answer from some other document
        return say(f"Файла **{missing}** нет в базе, поэтому ответить по нему я не могу.",
                   f"Die Datei **{missing}** ist nicht indexiert, deshalb kann ich dazu nichts sagen.",
                   f"The file **{missing}** is not indexed, so I cannot answer from it.",
                   missing_file=missing)
    hits = search(q, int(CFG.get("top_k", 8)), doc_ids or None)
    if not hits and doc_ids:
        return say("В этом файле нет текста, который можно прочитать (скорее всего, это скан).",
                   "Diese Datei enthält keinen lesbaren Text (vermutlich ein Scan).",
                   "This file has no readable text (probably a scan).")
    if not hits:
        return say("В проиндексированных документах об этом ничего нет.",
                   "Dazu steht nichts in den indexierten Dokumenten.",
                   "The indexed documents contain nothing about this.")
    ctx = "\n\n".join(f"[{n}] ({h['file']}{', S. ' + str(h['page']) if h['page'] else ''})\n{h['text']}"
                      for n, h in enumerate(hits, 1))
    def numbers(s: str) -> set:
        return {int(x) for g in re.findall(r"\[([\d,\s]+)\]", s) for x in re.findall(r"\d+", g)} & set(range(1, len(hits) + 1))

    talk = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Quellen:\n{ctx}\n\nFrage: {q}\n\n"
                                        f"WICHTIG: Antworte ausschließlich auf {question_language(q)}."}]
    text = llm(talk)
    if not numbers(text):       # small models sometimes forget the source numbers: remind once
        again = llm(talk + [{"role": "assistant", "content": text},
                            {"role": "user", "content": "Gib dieselbe Antwort noch einmal und setze hinter jede Aussage die Nummer der "
                             "Quelle, z. B. [2]. Steht die Antwort nicht in den Quellen, sag nur das, ohne Nummer. "
                             f"Sprache: {question_language(q)}."}])
        if numbers(again):
            text = again
    cited = numbers(text)
    for n, h in enumerate(hits, 1):
        h["n"] = n
        h["url"] = f"/api/file/{h['doc_id']}" + (f"#page={h['page']}" if h["page"] else "")
        h["cited"] = n in cited
        h["snippet"] = h["text"][:400]
    return {"answer": text, "sources": hits, "found": bool(cited), "elapsed": round(time.time() - t0, 1)}


# ---------------------------------------------------------------- HTTP
from fastapi import Body, FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse  # noqa: E402

app = FastAPI(title="LinArt Wissen")
LANGS = ("en", "de", "ru")


def err(status: int, code: str, arg: str = "") -> HTTPException:
    """The page translates the code (index.html, err_<code>)."""
    return HTTPException(status, {"code": code, "arg": arg})


@app.get("/", response_class=HTMLResponse)
def index():
    page = (RES / "static" / "index.html").read_text(encoding="utf-8")
    return page.replace('<html lang="auto">', f'<html lang="{CFG["lang"]}">') if CFG.get("lang") in LANGS else page


@app.post("/api/lang")
def set_lang(body: dict = Body(...)):
    if body.get("lang") not in LANGS:
        raise err(400, "lang")
    CFG["lang"] = body["lang"]
    save_cfg(CFG)
    return {"ok": True}


@app.get("/api/version")
def version():
    return {"app": "linart-wissen", "version": VERSION}


@app.get("/api/status")
def status():
    with db() as c:
        d = c.execute("SELECT COUNT(*) n, COALESCE(SUM(chunks),0) ch, COALESCE(SUM(scanned_pages),0) sc, "
                      "SUM(error IS NOT NULL) er FROM docs").fetchone()
    llm_ok = False
    try:
        with urllib.request.urlopen(CFG["llm_url"] + "/models", timeout=2):
            llm_ok = True
    except Exception:
        pass
    return {"docs": d["n"], "chunks": d["ch"], "scanned_pages": d["sc"], "doc_errors": d["er"] or 0,
            "folders": CFG["folders"], "llm_ok": llm_ok, "llm_model": CFG["llm_model"], "version": VERSION, **STATE}


@app.post("/api/ask")
def ask(body: dict = Body(...)):
    q = (body.get("q") or "").strip()
    if not q:
        raise err(400, "empty")
    try:
        return answer(q)
    except urllib.error.URLError:
        raise err(503, "lm")


@app.get("/api/search")
def api_search(q: str, k: int = 8):
    return search(q, k)


@app.get("/api/docs")
def docs():
    with db() as c:
        single = {f.lower() for f in CFG.get("files", [])}
        return [dict(r) | {"name": Path(r["path"]).name, "single": r["path"].lower() in single} for r in
                c.execute("SELECT id,path,pages,chunks,scanned_pages,indexed_at,error FROM docs ORDER BY path")]


@app.get("/api/file/{doc_id}")
def file(doc_id: int):
    with db() as c:
        r = c.execute("SELECT path FROM docs WHERE id=?", (doc_id,)).fetchone()
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404, "not found")
    p = Path(r["path"])
    media = "application/pdf" if p.suffix.lower() == ".pdf" else None
    return FileResponse(p, media_type=media, filename=p.name, content_disposition_type="inline")


@app.get("/api/text/{doc_id}")
def doc_text(doc_id: int):
    """Extracted text for the built-in viewer (everything except PDF)."""
    with db() as c:
        r = c.execute("SELECT path FROM docs WHERE id=?", (doc_id,)).fetchone()
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404, "not found")
    return {"name": Path(r["path"]).name, "text": "\n\n".join(t for _, t in extract_pages(Path(r["path"])))}


@app.get("/api/find")
def api_find(name: str):
    return find_on_disk(name)


def wait_and_index() -> None:
    while STATE["indexing"]:
        time.sleep(0.2)
    index_all()


@app.post("/api/files")
def add_file(body: dict = Body(...)):
    p = Path((body.get("path") or "").strip().strip('"'))
    if not p.is_file():
        raise err(400, "nofile", str(p))
    if p.suffix.lower() not in {e.lower() for e in CFG["extensions"]}:
        raise err(400, "format", p.suffix)
    if str(p).lower() not in {f.lower() for f in CFG.get("files", [])}:
        CFG["files"] = CFG.get("files", []) + [str(p)]
        save_cfg(CFG)
    wait_and_index()
    with db() as c:
        r = c.execute("SELECT id, chunks, scanned_pages, error FROM docs WHERE path=?", (str(p),)).fetchone()
    if not r or r["error"]:
        raise err(500, "read", (r and r["error"]) or p.name)
    return dict(r) | {"name": p.name}


@app.post("/api/files/remove")
def remove_file(body: dict = Body(...)):
    """Takes a single file out of the index; the file itself is not touched."""
    path = (body.get("path") or "").lower()
    CFG["files"] = [f for f in CFG.get("files", []) if f.lower() != path]
    save_cfg(CFG)
    wait_and_index()
    return {"ok": True}


@app.post("/api/folders")
def set_folders(body: dict = Body(...)):
    folders = [f.strip().strip('"') for f in body.get("folders", []) if f.strip()]
    bad = [f for f in folders if not Path(f).is_dir()]
    if bad:
        raise err(400, "nofolder", ", ".join(bad))
    CFG["folders"] = folders
    save_cfg(CFG)
    threading.Thread(target=index_all, daemon=True).start()
    return {"ok": True, "folders": folders}


@app.post("/api/reindex")
def reindex():
    threading.Thread(target=index_all, daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- cleanup of this PC (Windows only)
if sys.platform == "win32":
    import cleaner
    import housekeeping

    cleaner.setup(DATA, [APP], llm)
    app.include_router(cleaner.make_router(lambda: CFG.get("lang")))
    app.include_router(housekeeping.make_router())

    @app.get("/cleanup", response_class=HTMLResponse)
    def cleanup_page():
        page = (RES / "static" / "cleanup.html").read_text(encoding="utf-8")
        return page.replace('<html lang="auto">', f'<html lang="{CFG["lang"]}">') if CFG.get("lang") in LANGS else page


threading.Thread(target=indexer_loop, daemon=True).start()

if __name__ == "__main__":
    import uvicorn
    import webbrowser
    port = int(os.environ.get("WISSEN_PORT", "7890"))
    if os.environ.get("WISSEN_NO_BROWSER") != "1":
        threading.Timer(2.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
