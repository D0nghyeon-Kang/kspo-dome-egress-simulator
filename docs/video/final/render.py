import os, sys
from playwright.sync_api import sync_playwright
FPS=30; DUR=55.0; os.makedirs("/tmp/vid/frames", exist_ok=True)
with sync_playwright() as p:
    b=p.chromium.launch(); pg=b.new_page(viewport={"width":1920,"height":1080})
    pg.goto("file:///tmp/vid/film.html"); pg.wait_for_load_state("networkidle"); pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(1000)
    n=int(DUR*FPS)
    for f in range(n):
        pg.evaluate(f"render({f/FPS})")
        pg.screenshot(path=f"/tmp/vid/frames/{f:05d}.jpg", type="jpeg", quality=92)
    b.close()
print("frames", n)
