"""Draws the icon and the installer pictures into build/assets (needs Microsoft Edge and Pillow).

The LinArt mark is a pencil that draws the line under the name; for Wissen the line is cyan and ends in the Alps.
"""
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE / "assets"
OUT.mkdir(exist_ok=True)
EDGE = next(p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")) if p.exists())
BG, CYAN = "#161a20", "#6cd3e6"
PENCIL = ('<path fill="#ececec" d="M179 94C140 100 95 130 93 165V240C93 262 110 270 140 270 170 270 181 262 181 240z"/>'
          '<path fill="#9a9a9a" d="M200 89H270Q277 89 277 97V235C277 262 255 269 234 269 205 269 192 262 191 235V97Q191 89 200 89z"/>'
          '<path fill="#6e6e6e" d="M289 94C329 100 374 130 376 165V240C376 262 359 270 329 270 299 270 287 262 287 240z"/>'
          '<path fill="#ececec" d="M126 291 194 340 184 290 235 334 280 291 288 325 349 286 234 420z"/>')
LINE = f'fill="none" stroke="{CYAN}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"'
LOGO = (f'<svg width="290" viewBox="9 12 302 68" xmlns="http://www.w3.org/2000/svg">'
        f'<path {LINE} d="M36 74L246 74 257 61 262 67 273 46 283 63 288 58 297 74 308 74"/>'
        f'<text x="75" y="60" font-family="Segoe UI" font-size="27" fill="#b4b4b4">LinArt <tspan fill="#ececec" font-weight="600">Wissen</tspan></text>'
        f'<g transform="translate(-3.78 2.6) scale(.17)">{PENCIL}</g></svg>')
MARK = f'<svg width="{{w}}" viewBox="0 0 470 470" xmlns="http://www.w3.org/2000/svg">{PENCIL}<path fill="none" stroke="{CYAN}" stroke-width="24" stroke-linecap="round" stroke-linejoin="round" d="M234 420H400"/></svg>'
CENTER = "position:absolute;display:flex;flex-direction:column;align-items:center;justify-content:center;"
# three pictures on one page, cut out afterwards
HTML = f'''<body style="margin:0;background:transparent;font-family:'Segoe UI'">
<div style="{CENTER}left:0;top:0;width:328px;height:628px;background:{BG}">{LOGO}
 <div style="margin-top:36px;color:#8b97a4;font-size:13px;letter-spacing:.14em">LINART LABS</div></div>
<div style="{CENTER}left:400px;top:0;width:110px;height:110px;background:{BG}">{MARK.format(w=88)}</div>
<div style="{CENTER}left:400px;top:200px;width:256px;height:256px;background:{BG};border-radius:56px">{MARK.format(w=226)}</div></body>'''

with tempfile.TemporaryDirectory() as t:
    page, shot = Path(t) / "p.html", Path(t) / "p.png"
    page.write_text('<!doctype html><meta charset="utf-8">' + HTML, encoding="utf-8")
    subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--default-background-color=00000000", f"--user-data-dir={t}\\prof", "--window-size=900,800",
                    f"--screenshot={shot}", page.as_uri()], check=True, timeout=60,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    im = Image.open(shot).convert("RGBA")
    im.load()


def cut(x, y, w, h):
    return im.crop((2 * x, 2 * y, 2 * (x + w), 2 * (y + h)))


cut(0, 0, 328, 628).convert("RGB").save(OUT / "wizard_large.bmp")
cut(400, 0, 110, 110).convert("RGB").save(OUT / "wizard_small.bmp")
icon = cut(400, 200, 256, 256)
icon.resize((256, 256), Image.LANCZOS).save(OUT / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
im.crop((0, 0, 1320, 1256)).save(HERE / "preview.png")
print("assets:", *[p.name for p in OUT.iterdir()])
