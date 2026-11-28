"""1분 시연 영상 장면 촬영. 웹 서버(web/)가 localhost:8765에 떠 있어야 함.
python3 docs/video/film.py key   → 장면마다 대표 장면 한 장(/tmp/video/key)
python3 docs/video/film.py all   → 장면별 프레임(/tmp/video/frames/<장면>/0001.jpg …, 15fps)
"""
import asyncio, sys
from pathlib import Path
from playwright.async_api import async_playwright

BASE = "http://localhost:8765/"
OUT = Path("/tmp/video")
FPS = 15
VIEW = {"width": 1600, "height": 900}
SCALE = 1.2  # 1920×1080
MODE = sys.argv[1] if len(sys.argv) > 1 else "key"
ONLY = set(sys.argv[2:])  # 장면 이름을 주면 그 장면만 다시 찍음(예: all 04a_폐쇄)

SLIDE = "(f)=>{const sl=document.getElementById('pb-slider');sl.value=String(Math.round(sl.max*f));sl.dispatchEvent(new Event('input',{bubbles:true}));}"
HIDE = ".subnav{display:none!important} *{scroll-behavior:auto!important}"


async def shot(pg, path, **kw):
    path.parent.mkdir(parents=True, exist_ok=True)
    await pg.screenshot(path=str(path), type="jpeg", quality=92, timeout=180000, **kw)


async def frames(pg, name, n, step, skip=()):
    """step(i, t)로 화면을 바꾸고 프레임 n장. key 모드에서는 가운데 한 장만.
    3D는 소프트웨어 렌더링이라 한 장에 수십 초가 걸려, 3D 장면은 장수를 줄이고 편집에서 사이를 섞어 메웁니다."""
    if name in skip or (ONLY and name not in ONLY):
        return
    idx = [n // 2] if MODE == "key" else range(n)
    for i in idx:
        await step(i, i / max(1, n - 1))
        await pg.wait_for_timeout(60)
        p = OUT / "key" / f"{name}.jpg" if MODE == "key" else OUT / "frames" / name / f"{i + 1:04d}.jpg"
        await shot(pg, p)


async def top_of(pg, sel, pad=16):
    await pg.evaluate(f"(()=>{{const e=document.querySelector({sel!r});scrollTo(0,e.getBoundingClientRect().top+scrollY-{pad});}})()")
    await pg.wait_for_timeout(400)


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
        pg = await b.new_page(viewport=VIEW, device_scale_factor=SCALE)
        await pg.goto(BASE + "index.html")
        await pg.wait_for_function("document.getElementById('v3-status').hidden===true", timeout=180000)
        await pg.add_style_tag(content=HIDE)
        await pg.wait_for_timeout(5000)

        # 01 첫 화면: 결과 제목과 3D(재생 전 끝 장면 대신 줄이 긴 시점)
        await pg.evaluate(SLIDE, 570 / 880); await pg.wait_for_timeout(2500)
        async def s01(i, t): pass
        await frames(pg, "01_시작", 1, s01)  # 정지 화면 한 장(편집에서 천천히 확대)

        # 02 3D 재생: 종료 후 0분 → 12분을 9초에
        await top_of(pg, "#cond-strip", 10)
        async def s02(i, t): await pg.evaluate(SLIDE, 0.02 + t * (720 / 880 - 0.02))
        await frames(pg, "02_재생", 36, s02)  # 9초에 36장(4fps), 편집에서 프레임 사이를 섞음

        # 03 공연 당일 할 일
        # 여기부터는 평면도로 바꿔 3D 렌더링을 멈춤(3D가 떠 있으면 2D 화면도 한 장에 30초씩 걸림)
        await pg.evaluate("document.querySelector(\".view-toggle [data-view='plan']\").click()"); await pg.wait_for_timeout(800)
        await top_of(pg, "#band-act", 8)
        async def s03(i, t): pass
        await frames(pg, "03_안내", 1, s03)  # 정지 화면(편집에서 천천히 확대)

        # 04a 서쪽 게이트 폐쇄, 평면도로
        await pg.evaluate("scrollTo(0,0)")
        await pg.evaluate("document.querySelector('[data-sc=\"S1\"]').click()"); await pg.wait_for_timeout(2500)
        async def s04a(i, t): await pg.evaluate(SLIDE, 0.25 + t * 0.45)
        await frames(pg, "04a_폐쇄", FPS * 6, s04a)

        # 04b 출구 배정
        await pg.evaluate("document.querySelector('[data-sc=\"S4\"]').click()"); await pg.wait_for_timeout(2500)
        async def s04b(i, t): await pg.evaluate(SLIDE, 0.25 + t * 0.45)
        await frames(pg, "04b_배정", FPS * 6, s04b)

        # 05 실측 비교
        await pg.evaluate("document.querySelector(\".steps [data-tab='compare']\").click()"); await pg.wait_for_timeout(1500)
        await top_of(pg, "#band-truth", 8)
        async def s05(i, t): pass
        await frames(pg, "05_실측", 1, s05)

        # 06 보고서: A4를 천천히 아래로
        await pg.evaluate("document.querySelector(\".steps [data-tab='report']\").click()"); await pg.wait_for_timeout(1500)
        # 06은 긴 화면 한 장을 찍어 편집에서 위→아래로 천천히 훑음
        if MODE != "key" and (not ONLY or "06_보고서" in ONLY):
            await pg.evaluate("scrollTo(0,0)")
            y0 = await pg.evaluate("Math.round(document.querySelector('#report').getBoundingClientRect().top + scrollY - 8)")
            await pg.set_viewport_size({"width": 1600, "height": 900 + 520}); await pg.wait_for_timeout(800)
            await pg.evaluate(f"scrollTo(0,{y0})"); await pg.wait_for_timeout(500)
            await shot(pg, OUT / "frames" / "06_보고서" / "tall.jpg")
            await pg.set_viewport_size(VIEW)

        if MODE != "key":
            await b.close(); return
        # 04c 관객 화면(휴대폰)
        m = await b.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        await m.add_init_script("localStorage.setItem('my-lang','ko')")
        await m.goto(BASE + "my.html#Z2-S19"); await m.wait_for_selector("#out:not([hidden])"); await m.wait_for_timeout(800)
        y = await m.evaluate("document.querySelector('label[for=sec]').getBoundingClientRect().top+scrollY-16")
        await m.evaluate(f"scrollTo(0,{y})"); await m.wait_for_timeout(400)
        await shot(m, OUT / "phone.jpg")
        await b.close()

asyncio.run(main())
