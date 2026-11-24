from PIL import Image, ImageDraw, ImageFont
FB = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FR = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
NAVY = (27, 36, 51); ACC = (214, 69, 69)
def callout(im, n, box_xy, lines, target, k=2):
    d = ImageDraw.Draw(im)
    fb = ImageFont.truetype(FB, 15*k, index=1); fr = ImageFont.truetype(FR, 13*k, index=1)
    x, y = box_xy[0]*k, box_xy[1]*k
    pad = 10*k; r = 13*k
    w = max(d.textlength(lines[0], font=fb), *(d.textlength(l, font=fr) for l in lines[1:])) + pad*2 + r*2 + 8*k
    h = pad*2 + 20*k + 18*k*(len(lines)-1)
    tx, ty = target[0]*k, target[1]*k
    # 연결선: 상자 가장자리 가까운 점에서 대상까지
    cx = min(max(tx, x), x + w); cy = min(max(ty, y), y + h)
    d.line([(cx, cy), (tx, ty)], fill=ACC, width=3*k)
    d.ellipse([tx-6*k, ty-6*k, tx+6*k, ty+6*k], fill=ACC, outline="white", width=2*k)
    d.rounded_rectangle([x, y, x+w, y+h], radius=8*k, fill=NAVY)
    d.ellipse([x+pad, y+pad, x+pad+2*r, y+pad+2*r], fill=ACC)
    d.text((x+pad+r, y+pad+r), str(n), font=fb, fill="white", anchor="mm")
    d.text((x+pad+2*r+8*k, y+pad+2*k), lines[0], font=fb, fill="white")
    for i, l in enumerate(lines[1:]):
        d.text((x+pad+2*r+8*k, y+pad+24*k+18*k*i), l, font=fr, fill=(200, 210, 225))

im = Image.open("/tmp/doc/img/hero3d.png").convert("RGB")
callout(im, 1, (470, 140), ["시나리오를 누르면 바로 다시 재생", "기본·게이트 폐쇄·시차 퇴장·공연 배치"], (447, 161))
callout(im, 2, (30, 372), ["기둥 높이 = 문 앞 줄 길이", "색: 원활·주의·혼잡"], (255, 400))
callout(im, 3, (470, 204), ["가장 오래 기다리는 문", "동쪽 E-7 · 1분 35초"], (686, 268))
im.save("/tmp/doc/img/hero3d_a.png")

im = Image.open("/tmp/doc/img/hero2d.png").convert("RGB")
callout(im, 1, (30, 455), ["원 크기 = 지금 문 앞 줄", "재생 중 실시간으로 커지고 줄어듦"], (300, 330))
callout(im, 2, (520, 455), ["문 칩을 누르면 문별 상세", "시간대별 통과 인원·대기"], (808, 375))
callout(im, 3, (1010, 455), ["재생 위치", "퇴장 진행 곡선 위 점"], (1143, 313))
im.save("/tmp/doc/img/hero2d_a.png")
