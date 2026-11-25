"""시연 영상용 자막·카드 PNG(1920×1080)를 만듭니다. Figma '디자인 v2'의 자막 기준(글자 36·하단 48로 조금 줄임)을 따릅니다.

실행: python3 docs/video/make_cards.py [배포 주소]
- 자막 PNG는 배경이 투명해서 편집 프로그램에서 화면 녹화 위에 그대로 올리면 됩니다.
- 배포 주소를 주면 마지막 카드에 주소를 넣습니다(11/29 배포 후 다시 실행).
"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "cards"
URL = sys.argv[1] if len(sys.argv) > 1 else ""

# (파일 이름, 장면 표시, 자막 줄, 작은 주석)
SUBS = [
    ("01_시작", "1 / 6 · 병목 결과", ["공연이 끝나면 1만 4천 명이 문 9곳으로 몰립니다", "어느 문이 막힐까요?"], ""),
    ("02_재생", "2 / 6 · 3D 재생", ["기관 3D 모델 위에서 문마다 줄 길이를 재생합니다", "가장 오래 기다리는 곳은 동쪽 2-3문, 1분 35초"], ""),
    ("03_안내", "3 / 6 · 안내 인력·문구", ["막히는 곳과 시간대가", "안내 인력 배치표와 관객 안내 문구로 바로 나옵니다"], ""),
    ("04a_폐쇄", "4 / 6 · 시나리오 비교", ["게이트 하나를 닫으면", "가장 긴 대기가 3분 18초로 늘어납니다"], ""),
    ("04b_배정", "4 / 6 · 시나리오 비교", ["7개 구역의 출구만 바꿔 안내하면", "가장 긴 줄이 456명에서 191명으로 줄어듭니다"], "스탠드 만석 기준"),
    ("04c_관객", "4 / 6 · 관객 화면", ["관객은 내 구역만 고르면", "나갈 출구를 봅니다"], ""),
    ("05_실측", "5 / 6 · 실측 비교", ["실제 로이킴 공연에서 5분마다 모은 공원 인구로", "계산을 맞춰 봤습니다"], ""),
    ("06_보고서", "6 / 6 · 보고서", ["결과는 A4 한 장 보고서로", "안전관리 회의와 재해대처계획 검토에 씁니다"], ""),
]

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;700;900&display=swap');
* { margin: 0; box-sizing: border-box; }
html, body { width: 1920px; height: 1080px; font-family: 'Noto Sans KR', 'Noto Sans CJK KR', sans-serif; word-break: keep-all; }
.sub { position: absolute; left: 50%; bottom: 48px; transform: translateX(-50%); background: rgba(27,36,51,.88);
  border-radius: 12px; padding: 12px 32px 14px; text-align: center; max-width: 1600px; }
.sub small { display: block; color: #a9c9e8; font-size: 18px; font-weight: 500; margin-bottom: 2px; }
.sub p { color: #fff; font-size: 36px; font-weight: 700; line-height: 1.35; white-space: nowrap; }
.sub em { display: block; font-style: normal; color: #c3ccd9; font-size: 18px; margin-top: 2px; }
.card { width: 1920px; height: 1080px; background: #1b2433; color: #fff; display: flex; flex-direction: column;
  align-items: center; justify-content: center; text-align: center; }
.card .bar { width: 120px; height: 6px; border-radius: 3px; background: #4a6285; margin-bottom: 56px; }
.card h1 { font-size: 96px; font-weight: 900; line-height: 1.15; letter-spacing: -0.02em; }
.card h2 { font-size: 32px; font-weight: 700; color: #a9c9e8; margin-top: 40px; }
.card .url { margin-top: 56px; font-size: 40px; font-weight: 700; background: #fff; color: #1b2433; border-radius: 12px; padding: 14px 32px; }
.card .meta { margin-top: 28px; font-size: 22px; color: #9aa6b8; }
"""


def page(body):
    return f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>"


def main():
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1920, "height": 1080})
        shots = []
        for name, scene, lines, note in SUBS:
            body = f"<div class='sub'><small>{scene}</small>" + "".join(f"<p>{l}</p>" for l in lines) + (f"<em>{note}</em>" if note else "") + "</div>"
            shots.append((f"자막_{name}.png", page(body), True))
        shots.append(("카드_00_타이틀.png", page("<div class='card'><div class='bar'></div><h1>공연이 끝나고 15분,<br>어느 문이 막힐까</h1><h2>KSPO DOME 공연 퇴장 안전 시뮬레이터 · 1분 시연</h2></div>"), False))
        end = "<div class='card'><h1 style='font-size:72px'>KSPO DOME<br>공연 퇴장 안전 시뮬레이터</h1>"
        end += f"<div class='url'>{URL}</div>" if URL else ""
        end += "<p class='meta'>2026 한국체육산업개발 공공데이터 활용 경진대회 · 강동현 · 정의석 · 이승원</p></div>"
        shots.append(("카드_99_마무리.png", page(end), False))
        for fn, html, transparent in shots:
            pg.set_content(html)
            pg.wait_for_timeout(600)
            pg.screenshot(path=str(OUT / fn), omit_background=transparent)
        b.close()
    print(f"{len(shots)}장 저장: {OUT}")


if __name__ == "__main__":
    main()
