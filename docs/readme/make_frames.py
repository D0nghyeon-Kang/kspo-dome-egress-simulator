"""README 화면 사진을 같은 틀(밝은 배경 + 브라우저 창, 보고서는 A4 종이)로 감쌉니다.
먼저 python3 docs/proposal/shots.py 로 /tmp/doc/img/*.png를 찍은 뒤 실행:
python3 docs/readme/make_frames.py   → docs/readme/{headline,result,actions,compare,truth,report}.jpg
색·그림자·모서리는 휴대폰 목업(phone_mock.html, Figma 'Phone frame')과 맞춤.
"""
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright
from PIL import Image

SRC = Path("/tmp/doc/img")
OUT = Path(__file__).parent
TITLE = "KSPO DOME 공연 퇴장 안전 시뮬레이터"

CSS = """
html,body{margin:0}
body{display:inline-block;padding:56px 64px 72px;background:linear-gradient(#f4f6f9,#e1e7ef);font-family:'Noto Sans KR',system-ui,sans-serif}
.win{width:var(--w);border-radius:14px;overflow:hidden;background:#fff;
  box-shadow:0 0 0 1px rgba(16,24,40,.08),0 30px 60px -14px rgba(16,24,40,.28)}
.bar{height:40px;display:flex;align-items:center;gap:8px;padding:0 16px;background:#f7f8fa;border-bottom:1px solid #e6e9ee;position:relative}
.dot{width:12px;height:12px;border-radius:50%;background:#d5dae2}
.url{position:absolute;left:50%;transform:translateX(-50%);height:24px;padding:0 18px;border-radius:12px;background:#eceff3;
  color:#5b6676;font-size:12.5px;line-height:24px;white-space:nowrap}
.win img,.paper img{display:block;width:100%}
.pad{padding:22px 26px 26px}
.paper{width:var(--w);background:#fff;box-shadow:0 0 0 1px rgba(16,24,40,.06),0 24px 50px -12px rgba(16,24,40,.25);
  height:var(--h);overflow:hidden;position:relative}
.paper::after{content:"";position:absolute;left:0;right:0;bottom:0;height:90px;background:linear-gradient(rgba(255,255,255,0),#fff)}
"""

JOBS = [  # (출력, 원본, 틀, 화면 폭(px), 종이 높이)
    ("headline", "headline.png", "win", 1240, None),
    ("result", "hero3d.png", "win", 1240, None),
    ("actions", "actions.png", "win-pad", 1240, None),
    ("compare", "ab.png", "win-pad", 1240, None),
    ("truth", "truth_cyp.png", "win-pad", 1240, None),
    ("report", "report.png", "paper", 760, 760),
]


def html(src, kind, w, h):
    img = f'<img src="file://{SRC / src}">'
    if kind == "paper":
        body = f'<div class="paper" style="--w:{w}px;--h:{h}px">{img}</div>'
    else:
        body = (f'<div class="win" style="--w:{w}px"><div class="bar"><i class="dot"></i><i class="dot"></i><i class="dot"></i>'
                f'<span class="url">{TITLE}</span></div>'
                + (f'<div class="pad">{img}</div>' if kind == "win-pad" else img) + '</div>')
    return f"<!doctype html><meta charset=utf-8><style>{CSS}</style>{body}"


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page(viewport={"width": 1500, "height": 900}, device_scale_factor=2)
        for name, src, kind, w, h in JOBS:
            tmp = Path(f"/tmp/frame_{name}.html"); tmp.write_text(html(src, kind, w, h), encoding="utf-8")
            await pg.goto(f"file://{tmp}"); await pg.wait_for_timeout(300)
            box = await pg.evaluate("(()=>{const r=document.body.getBoundingClientRect();return [r.width,r.height]})()")
            png = Path(f"/tmp/frame_{name}.png")
            await pg.screenshot(path=str(png), clip={"x": 0, "y": 0, "width": box[0], "height": box[1]})
            im = Image.open(png).convert("RGB")
            width = 900 if kind == "paper" else 1400
            im.resize((width, round(im.height * width / im.width)), Image.LANCZOS).save(OUT / f"{name}.jpg", quality=88, optimize=True)
            print(name, im.size)
        await b.close()

asyncio.run(main())
