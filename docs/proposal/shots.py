import asyncio
from playwright.async_api import async_playwright
O="/tmp/doc/img/"
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--use-gl=swiftshader","--enable-webgl","--ignore-gpu-blocklist"])
        pg = await b.new_page(viewport={"width":1440,"height":900}, device_scale_factor=2)
        await pg.goto("http://localhost:8765/index.html")
        await pg.wait_for_function("document.getElementById('v3-status').hidden===true", timeout=180000)
        await pg.add_style_tag(content=".subnav{display:none!important}")  # 캡처 위치를 예전과 같게
        await pg.wait_for_timeout(6000)
        # 3D는 줄이 가장 긴 무렵(종료 후 약 9분 30초)으로 옮겨 기둥이 보이게 함
        await pg.evaluate("(()=>{const sl=document.getElementById('pb-slider');sl.value=String(Math.round(sl.max*570/880));sl.dispatchEvent(new Event('input',{bubbles:true}));})()")
        await pg.wait_for_timeout(3000)
        await pg.set_viewport_size({"width":1440,"height":1040}); await pg.wait_for_timeout(2500)
        await pg.evaluate("scrollTo(0,0)"); top = await pg.evaluate("Math.round(document.getElementById('cond-strip').getBoundingClientRect().top - 6)"); print("3d top", top)  # 조건 줄부터(위 문장 길이가 바뀌어도 같은 구도)
        await pg.screenshot(path=O+"hero3d.png", clip={"x":32,"y":top,"width":1376,"height":750}, timeout=120000)
        await pg.set_viewport_size({"width":1440,"height":900}); await pg.wait_for_timeout(1000)
        # 평면도 재생 중간
        await pg.evaluate("document.querySelector(\".view-toggle [data-view='plan']\").click()"); await pg.wait_for_timeout(500)
        await pg.evaluate("(()=>{const sl=document.getElementById('pb-slider');sl.value=String(Math.round(sl.max*570/880));sl.dispatchEvent(new Event('input',{bubbles:true}));})()"); await pg.wait_for_timeout(2500)
        top = await pg.evaluate("Math.round(document.getElementById('cond-strip').getBoundingClientRect().top + scrollY - 6)")
        await pg.screenshot(path=O+"hero2d.png", clip={"x":32,"y":top,"width":1376,"height":630})
        el = await pg.query_selector(".actions"); await el.scroll_into_view_if_needed(); await el.screenshot(path=O+"actions.png")
        await pg.evaluate("document.querySelector(\".steps [data-tab='compare']\").click()"); await pg.wait_for_timeout(1500)
        el = await pg.query_selector("#compare"); await el.screenshot(path=O+"compare_table.png")
        el = await pg.query_selector(".grid-ab"); await el.screenshot(path=O+"ab.png")
        el = await pg.query_selector("#truth"); await el.screenshot(path=O+"truth.png")
        await pg.evaluate("document.querySelector(\".steps [data-tab='report']\").click()"); await pg.wait_for_timeout(1500)
        el = await pg.query_selector("#report"); await el.screenshot(path=O+"report.png")
        await pg.evaluate("document.querySelector(\".steps [data-tab='input']\").click()"); await pg.wait_for_timeout(1000)
        await pg.screenshot(path=O+"input.png", full_page=False)
        m = await b.new_page(viewport={"width":390,"height":844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        await m.goto("http://localhost:8765/index.html"); await m.wait_for_timeout(2500)
        await m.evaluate("document.querySelector(\".view-toggle [data-view='3d']\").click()")
        await m.wait_for_function("document.getElementById('v3-status').hidden===true", timeout=180000)
        await m.wait_for_timeout(6000)
        await m.screenshot(path=O+"mobile.png")
        await b.close()
asyncio.run(main())
