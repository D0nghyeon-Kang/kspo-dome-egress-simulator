"""구역(S01~S52) → 관중석 출입구(P2-C)·3층 계단(S3) 연결 추정표를 만든다.

방법
- 좌석배치도(좌석배치도.jpg)의 구역 경계선에서 구역별 각도 범위를 구했다(도면 중심 기준, 위쪽 0°, 시계 방향).
- 좌석배치도는 평면도를 시계 방향으로 90° 돌린 그림이다(BOX 1~8 위치와 2층 좌석 덩어리 끝이 맞는 것으로 확인).
  평면도 각도 = 좌석배치도 각도 − 90°. 평면도 각도는 북쪽(2-2문) 0°, 시계 방향.
- 출입구·계단 위치는 KSPO_DOME_verification_이승원_1118.pdf 4·5쪽 위치도의 표시점에서 읽었다.
- 구역 안의 좌석은 각도상 가장 가까운 출입구(2층) 또는 계단(3층)으로 간다고 가정하고,
  구역 각도 범위가 두 시설의 중간 각도로 나뉘는 비율을 배분비율로 썼다.
- 전부 도면 판독에 근거한 추정이다. 실제 동선·개방 여부·줄(열)별 차이는 확인하지 않았다.
"""
import csv, math
from pathlib import Path

ROT = -90.0
SEATS = {1:282,2:282,3:282,4:282,5:292,6:292,7:292,8:292,9:292,10:292,11:292,12:282,13:282,14:282,15:282,16:310,17:310,
         18:311,19:311,20:312,21:310,22:308,23:417,24:270,25:236,26:217,27:248,28:247,29:244,30:259,31:306,32:326,33:250,
         34:245,35:326,36:306,37:269,38:241,39:248,40:248,41:219,42:244,43:277,44:288,45:329,46:221,47:206,48:116,49:104,
         50:176,51:160,52:233}
# 좌석배치도 각도(위 0°, 시계 방향). 경계선 검출값. *는 선이 짧아 검출되지 않아 등간격으로 보간한 값.
SM2 = {1:(336.4,350.05),2:(350.05,3.72),3:(3.72,17.36),4:(17.36,31.0),          # 양끝 336.4·31.0은 구역 폭으로 외삽*
       5:(40.4,54.6),6:(54.6,68.83),7:(68.83,83.09),8:(83.09,97.28),9:(97.28,111.48),10:(111.48,125.71),11:(125.71,139.9),
       12:(149.5,162.93),13:(162.93,176.32),14:(176.32,189.8),15:(189.8,203.3),
       16:(219.6,234.08),17:(234.08,248.77),18:(248.77,263.3),19:(263.3,277.8),20:(277.8,292.41),21:(292.41,306.62),22:(306.62,321.1)}
B3 = [348.89,0.17,11.53,22.79,34.01,45.24,56.43,67.69,78.9,90.12,101.32,112.51,123.7,134.94,146.15,157.3,168.52,179.82,
      191.06,202.05,219.13,236.08,247.37,258.6,269.83,281.2,292.52,303.96,320.87,337.65,348.89]   # 25구역 시작 ~ 24구역 끝 (258.6·281.2 보간*)
ORDER3 = [25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,23,24]
SM3 = {z:(B3[i],B3[i+1]) for i,z in enumerate(ORDER3)}
# 평면도 각도(북 0°, 시계 방향). 위치도 표시점 판독.
P2 = {"P2-C01":359.9,"P2-C02":22.5,"P2-C03":48.5,"P2-C04":86.8,"P2-C05":116.5,"P2-C06":146.4,"P2-C07":164.8,
      "P2-C08":195.1,"P2-C09":213.8,"P2-C10":244.0,"P2-C11":273.3,"P2-C12":311.5,"P2-C13":337.4}
S3 = {"S3-01":(0.0,"바깥"),"S3-02":(0.0,"안"),"S3-03":(23.5,"안"),"S3-04":(34.8,"바깥"),"S3-05":(50.1,"안"),"S3-06":(68.9,"바깥"),
      "S3-07":(88.3,"안"),"S3-08":(103.0,"바깥"),"S3-09":(117.9,"안"),"S3-10":(136.1,"바깥"),"S3-11":(146.9,"안"),
      "S3-12":(158.0,"바깥"),"S3-13":(165.3,"안"),"S3-17":(194.9,"안"),"S3-18":(202.2,"바깥"),"S3-19":(212.5,"안"),
      "S3-20":(223.5,"바깥"),"S3-21":(241.8,"안"),"S3-22":(257.0,"바깥"),"S3-23":(271.7,"안"),"S3-24":(291.2,"바깥"),
      "S3-25":(309.5,"안"),"S3-26":(325.3,"바깥"),"S3-27":(336.6,"안")}   # S3-14~16은 하부 연결 미확인이라 제외
MIN_SHARE = 0.10

def norm(a): return a % 360.0
def span(a, b): return (b - a) % 360.0

def shares(lo, hi, points):
    """구역 [lo,hi)를 각도상 가장 가까운 시설로 나눈 비율. points: {이름: 각도} (같은 각도는 한 묶음)"""
    groups = {}
    for name, ang in points.items(): groups.setdefault(round(ang, 2), []).append(name)
    angs = sorted(groups)
    cuts = [norm(angs[i] + span(angs[i], angs[(i+1) % len(angs)]) / 2) for i in range(len(angs))]  # i와 i+1 사이 중간
    width = span(lo, hi); out = {}
    for i, a in enumerate(angs):
        c0, c1 = cuts[i-1], cuts[i]                       # 이 시설이 맡는 각도 구간
        # [lo,hi) ∩ [c0,c1) 를 lo 기준 상대각으로 계산
        s, e = span(lo, c0), span(lo, c1)
        if s > e: segs = [(0, e), (s, 360)]
        else: segs = [(s, e)]
        ov = sum(max(0, min(e2, width) - max(s2, 0)) for s2, e2 in segs)
        if ov > 1e-9: out["+".join(sorted(groups[a]))] = ov / width
    return out

def tidy(sh):
    keep = {k: v for k, v in sh.items() if v >= MIN_SHARE}
    tot = sum(keep.values()); keep = {k: v / tot for k, v in keep.items()}
    r = {k: round(v * 20) / 20 for k, v in keep.items()}                # 5% 단위
    k_max = max(r, key=r.get); r[k_max] = round(r[k_max] + (1 - sum(r.values())), 2)
    return r

rows, load = [], {}
for z in range(1, 53):
    floor = 2 if z <= 22 else 3
    lo, hi = (SM2 if floor == 2 else SM3)[z]
    flo, fhi = norm(lo + ROT), norm(hi + ROT)
    pts = P2 if floor == 2 else {k: v[0] for k, v in S3.items()}
    sh = tidy(shares(flo, fhi, pts))
    for name, frac in sorted(sh.items(), key=lambda kv: -kv[1]):
        for one in name.split("+"):
            f = frac / len(name.split("+"))
            ang = pts[one]
            kind = "관중석 출입구" if floor == 2 else f"계단({S3[one][1]}쪽 줄)"
            mid = norm(flo + span(flo, fhi) / 2)
            dist = min(span(mid, ang), span(ang, mid))
            note = (f"좌석배치도 구역 경계 {flo:.0f}°~{fhi:.0f}°(평면도 기준, 북 0°·시계 방향), {one} {ang:.0f}°, "
                    f"구역 중심과 {dist:.0f}° 차이. 각도상 가장 가까운 {kind}")
            if "+" in name: note += ". 같은 각도에 안쪽·바깥쪽 계단이 겹쳐 반씩 나눔"
            rows.append([f"S{z:02d}", floor, SEATS[z], one, f"{f:.3f}".rstrip("0").rstrip("."), round(SEATS[z] * f), note, "추정"])
            load[one] = load.get(one, 0) + SEATS[z] * f
rows.append(["ACCESSIBLE", 2, 82, "P2-C13;P2-C01;P2-C02", "", "", "좌석배치도에서 5~11구역 뒤쪽(평면도 북쪽) 띠. 인접 출입구 후보만 적음. 휠체어 동선은 미확인", "미확인"])
rows.append(["BOX_ALL", 3, 121, "", "", "", "BOX 1~4는 평면도 북서(약 280°~320°), 5~8은 북동(약 40°~85°). 전용 출입 동선 미확인이라 배정하지 않음", "미확인"])
rows.append(["FLOOR", 1, "", "", "", "", "공연별 배치 미확인", "미확인"])
out = Path(__file__).with_name("zone_exit_links.csv")
with out.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f); w.writerow(["구역ID", "층", "좌석수", "출입구ID", "배분비율", "배분좌석수", "근거", "확실도"]); w.writerows(rows)
with Path(__file__).with_name("zone_exit_load_check.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f); w.writerow(["출입구ID", "배정좌석수_추정", "평면도각도"])
    for k in sorted(load): w.writerow([k, round(load[k]), (P2.get(k) if k in P2 else S3[k][0])])
print(f"{out.name}: {len(rows)}행")
z2 = sum(SEATS[z] for z in range(1, 23)); z3 = sum(SEATS[z] for z in range(23, 53))
print("2층 좌석", z2, "배정합", round(sum(v for k, v in load.items() if k in P2)), "| 3층 좌석", z3, "배정합", round(sum(v for k, v in load.items() if k in S3)))
for k in sorted(load): print(f"  {k}: {load[k]:.0f}")
zs = {}
for r in rows[:-3]: zs.setdefault(r[0], []).append(f"{r[3]} {float(r[4])*100:.0f}%")
for k, v in zs.items(): print(k, ", ".join(v))
