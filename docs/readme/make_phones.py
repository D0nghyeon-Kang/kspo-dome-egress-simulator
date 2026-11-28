"""관객 화면 휴대폰 목업 PNG (README·소개·영상용). 휴대폰 테두리는 Figma 'Phone frame' 컴포넌트와 같은 치수.
python3 docs/readme/make_phones.py  → /tmp/video/phones.png, phone_19.png, phone_30.png, docs/readme/audience.jpg
실제 my.html을 iframe으로 띄워 찍으므로 화면 문구는 늘 사이트와 같습니다.
"""
import asyncio, shutil, subprocess, time
from pathlib import Path
from playwright.async_api import async_playwright
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
TMP = ROOT / "web" / "_phone_mock.html"
OUT = Path("/tmp/video"); OUT.mkdir(parents=True, exist_ok=True)


async def shoot():
    async with async_playwright() as p:
        b = await p.chromium.launch(); c = await b.new_context(device_scale_factor=2)
        await c.add_init_script("try{localStorage.setItem('my-lang','ko')}catch(e){}")
        for h, w, name in [("Z2-S19,Z3-S30", 1400, "phones"), ("Z2-S19", 700, "phone_19"), ("Z3-S30", 700, "phone_30")]:
            pg = await c.new_page(); await pg.set_viewport_size({"width": w, "height": 1060})
            await pg.goto(f"http://localhost:8766/_phone_mock.html#{h}"); await pg.wait_for_timeout(2500)
            await pg.screenshot(path=str(OUT / f"{name}.png"))
        await b.close()


shutil.copy(Path(__file__).with_name("phone_mock.html"), TMP)
srv = subprocess.Popen(["python3", "-m", "http.server", "8766"], cwd=ROOT / "web", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    time.sleep(1); asyncio.run(shoot())
finally:
    srv.terminate(); TMP.unlink(missing_ok=True)
im = Image.open(OUT / "phones.png").convert("RGB")
im.resize((1400, round(im.height * 1400 / im.width)), Image.LANCZOS).save(ROOT / "docs/readme/audience.jpg", quality=88, optimize=True)
print("ok")
