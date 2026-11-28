"""촬영한 장면(film.py)과 자막·카드(make_cards.py)를 이어 1분 시연 영상으로 만듭니다.
python3 docs/video/edit.py [출력.mp4]   (기본 /tmp/video/시연.mp4)
장면마다 mp4 하나를 만들고 concat으로 잇습니다(같은 크기·30fps·같은 인코더 설정).
"""
import subprocess, sys
from pathlib import Path

HERE = Path(__file__).parent
CARDS = HERE / "cards"
V = Path("/tmp/video")
PARTS = V / "parts"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else V / "시연.mp4"
ENC = ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", "30"]

# (이름, 원본, 길이(초), 자막) — 원본이 폴더면 15fps 프레임, 파일이면 정지 화면
SCENES = [
    ("00", CARDS / "카드_00_타이틀.png", 3.0, None),
    ("01", V / "frames/01_시작/0001.jpg", 6.0, "자막_01_시작.png"),  # 정지 화면을 천천히 확대
    ("02", V / "frames/02_재생", None, "자막_02_재생.png"),
    ("03", V / "frames/03_안내/0001.jpg", 7.0, "자막_03_안내.png"),
    ("04a", V / "frames/04a_폐쇄", None, "자막_04a_폐쇄.png"),
    ("04b", V / "frames/04b_배정", None, "자막_04b_배정.png"),
    ("04c", V / "s04c.png", 6.0, "자막_04c_관객.png"),
    ("05", V / "frames/05_실측/0001.jpg", 6.0, "자막_05_실측.png"),
    ("06", V / "frames/06_보고서/tall.jpg", 7.0, "자막_06_보고서.png"),  # 긴 화면을 위→아래로 훑음
    ("99", CARDS / "카드_99_마무리.png", 4.0, None),
]


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def scene(name, src, dur, sub):
    out = PARTS / f"{name}.mp4"
    tmp = PARTS / f"{name}.part.mp4"
    if src.is_dir():
        n = len(list(src.glob("*.jpg")))
        rate = 4 if name == "02" else 15  # 3D 재생은 4fps로 찍고 프레임 사이를 섞어 30fps로
        dur = n / rate
        inputs = ["-framerate", str(rate), "-i", str(src / "%04d.jpg")]
        base = ("[0:v]scale=1920:1080,framerate=fps=30:interp_start=0:interp_end=255,format=yuv420p" if rate < 15
                else "[0:v]fps=30,scale=1920:1080,format=yuv420p")
    else:
        inputs = ["-framerate", "30", "-i", str(src)]
        frames = round(dur * 30)
        if name == "06":  # 긴 보고서 화면을 아래로 천천히(앞 0.8초는 멈춤)
            base = (f"[0:v]format=yuv420p,loop=-1:1,trim=duration={dur},setpts=N/30/TB,"
                    f"crop=1920:1080:0:'(ih-1080)*max(0,min(1,(t-0.8)/{dur - 1.3}))',format=yuv420p")
        elif name in ("01", "03", "05"):  # 정지 화면을 100% → 104%로 천천히 확대
            base = (f"[0:v]scale=3840:2160,zoompan=z='1+0.04*on/{frames}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':"
                    f"d={frames}:s=1920x1080:fps=30,format=yuv420p")
        else:
            base = f"[0:v]scale=1920:1080,format=yuv420p,loop=-1:1,trim=duration={dur}"
    fade = f",fade=t=in:st=0:d=0.4" if name == "00" else ""
    fade += f",fade=t=out:st={dur - 0.6:.2f}:d=0.6" if name == "99" else ""
    if sub:
        inputs += ["-framerate", "30", "-i", str(CARDS / sub)]
        graph = (f"{base}{fade}[b];[1:v]format=rgba,loop=-1:1,trim=duration={dur},"
                 f"fade=t=in:st=0.15:d=0.35:alpha=1[s];[b][s]overlay=0:0:format=auto,format=yuv420p[v]")
    else:
        graph = f"{base}{fade}[v]"
    run(["ffmpeg", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-t", f"{dur:.3f}", *ENC, str(tmp)])
    tmp.rename(out)
    return out, dur


def main():
    PARTS.mkdir(parents=True, exist_ok=True)
    files, total = [], 0.0
    for name, src, dur, sub in SCENES:
        f, d = scene(name, src, dur, sub)
        files.append(f); total += d
        print(f"{name}: {d:.1f}초")
    lst = PARTS / "list.txt"
    lst.write_text("".join(f"file '{f}'\n" for f in files), encoding="utf-8")
    tmp = OUT.with_name(OUT.stem + ".part.mp4")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(tmp)])
    tmp.rename(OUT)
    print(f"→ {OUT} ({total:.1f}초)")


if __name__ == "__main__":
    main()
