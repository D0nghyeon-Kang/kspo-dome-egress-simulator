"""올림픽공원 주변 역 승차 인원: 대형 공연일 vs 같은 요일 비공연일 비교표 (2025년).

실행: python make_subway_compare.py <서울교통공사 시간대별 CSV> <공연·날씨 연계 CSV> <교통카드 일별 3개 역 CSV>

입력
1. 서울교통공사_역별 일별 시간대별 승하차인원_20251231.csv  (공공데이터포털 15048032, cp949) — 1~8호선만 있음
2. 올림픽공원_2025_공연_날씨_연계_원본.csv                    (팀 드라이브 03_공공데이터 원본, 한국체육산업개발)
3. 서울시 지하철호선별 역별 승하차 인원 정보 2025년 1~12월   (서울 열린데이터광장 OA-12914) 중 세 역만 추린 파일 — 9호선 포함, 일 단위

날짜 구분
- 대형 공연일: 그날 시간대별 '공연관람객수' 최댓값이 8,000명 이상이고 마지막 공연 시간대가 19시 이후
- 비공연일: 공연명이 하나도 없는 날
- 소규모 공연일: 최대 관람객수 3,500명 미만
- 공휴일(연휴·대체공휴일 포함)과 공연 자료에 날짜 자체가 없는 날은 뺐다.
- 누락 의심일: 비공연일·소규모 공연일인데 올림픽공원역(5호선) 20시 이후 어느 한 시간대 승차가 800명 이상인 날.
  공연 자료에 없는 행사가 있었던 것으로 보고 기준일에서 뺐다(목록은 suspect_days.csv).
- 공연 자료에 공연장 구분이 없다. KSPO DOME만 고른 것이 아니라 올림픽공원 전체 공연 기준이다.
"""
import sys
from pathlib import Path
import pandas as pd

metro_path, concert_path, card_path = map(Path, sys.argv[1:4])
out = Path(__file__).parent / "subway"; out.mkdir(exist_ok=True)
BIG, SMALL, SPIKE = 8_000, 3_500, 800
HOURS = ["18-19시간대", "19-20시간대", "20-21시간대", "21-22시간대", "22-23시간대", "23-24시간대", "24시이후"]
NIGHT = HOURS[2:]
WD = "월화수목금토일"

# ── 시간대별 승차 (5호선 올림픽공원, 8호선 몽촌토성)
m = pd.read_csv(metro_path, encoding="cp949")
m = m[m["역명"].isin(["올림픽공원(한국체대)", "몽촌토성(평화의문)"]) & (m["승하차구분"] == "승차")].copy()
m["날짜"] = pd.to_datetime(m["수송일자"]).dt.date
m["역"] = m["역명"].str.replace(r"\(.*\)", "", regex=True) + "(" + m["호선"] + ")"
m[["날짜", "역"] + HOURS].sort_values(["날짜", "역"]).to_csv(out / "raw_hourly_boarding_2025.csv", index=False, encoding="utf-8-sig")
hourly = {s: g.set_index("날짜")[HOURS].assign(밤합계_20시이후=lambda d: d[NIGHT].sum(axis=1)) for s, g in m.groupby("역")}
olp5 = hourly["올림픽공원(5호선)"]

# ── 일별 승차 (9호선 포함)
k = pd.read_csv(card_path, encoding="utf-8-sig")
k["날짜"] = pd.to_datetime(k["사용일자"].astype(str)).dt.date
k["역"] = k["역명"].str.replace(r"\(.*\)", "", regex=True) + "(" + k["노선명"].str.replace("2~3단계", "") + ")"
daily = k.pivot_table(index="날짜", columns="역", values="승차총승객수", aggfunc="sum")
DCOLS = ["올림픽공원(5호선)", "올림픽공원(9호선)", "한성백제(9호선)", "몽촌토성(8호선)"]
daily = daily[DCOLS]; daily["네 곳 합계"] = daily.sum(axis=1)
daily.reset_index().to_csv(out / "raw_daily_boarding_2025.csv", index=False, encoding="utf-8-sig")

# ── 공연 자료 → 날짜 구분
c = pd.read_csv(concert_path, encoding="utf-8-sig")
c["dt"] = pd.to_datetime(c["ISSUED_DATE"]); c["날짜"] = c["dt"].dt.date; c["hour"] = c["dt"].dt.hour
has = c["공연명"].notna() & (c["공연명"].astype(str).str.strip() != "")
def names(s):
    seen = []
    for cell in s.dropna():
        for part in str(cell).replace("\n", "").split(","):
            p = part.strip()
            if p and p not in seen: seen.append(p)
    return " / ".join(seen)
ev = c[has].groupby("날짜").agg(최대관람객수=("공연관람객수", "max"), 마지막공연시간대=("hour", "max"), 공연명=("공연명", names))
days = pd.DataFrame(index=pd.Index(sorted(daily.index), name="날짜"))
days["요일"] = [WD[pd.Timestamp(d).weekday()] for d in days.index]
days["공휴일"] = c.groupby("날짜")["휴일"].first().reindex(days.index)
days = days.join(ev)
days["구분"] = "중간 규모·낮 공연"
days.loc[days["최대관람객수"].isna(), "구분"] = "비공연일"
days.loc[days["최대관람객수"] < SMALL, "구분"] = "소규모 공연일"
days.loc[(days["최대관람객수"] >= BIG) & (days["마지막공연시간대"] >= 19), "구분"] = "대형 공연일"
spike = olp5[NIGHT].max(axis=1).reindex(days.index)
days["올림픽공원5호선_20시이후_최대시간대승차"] = spike
days.loc[days["구분"].isin(["비공연일", "소규모 공연일"]) & (spike >= SPIKE), "구분"] = "누락 의심(제외)"
days.loc[days["공휴일"].notna(), "구분"] = "공휴일(제외)"
days.loc[~days.index.isin(c["날짜"].unique()), "구분"] = "공연자료 없음(제외)"
days.reset_index().to_csv(out / "day_classification_2025.csv", index=False, encoding="utf-8-sig")
sus = days[(days["구분"] == "누락 의심(제외)") | ((days["구분"] == "공연자료 없음(제외)") & (spike >= SPIKE))]
sus.reset_index()[["날짜", "요일", "구분", "최대관람객수", "공연명", "올림픽공원5호선_20시이후_최대시간대승차"]].to_csv(out / "suspect_days.csv", index=False, encoding="utf-8-sig")

def base_days(wd):
    """같은 요일 비공연일. 없으면 주말은 소규모 공연일을 참고 기준으로 쓴다."""
    b = days[(days["요일"] == wd) & (days["구분"] == "비공연일")]
    if len(b) >= 3: return b, "같은 요일 비공연일"
    b = days[days["요일"].isin(["토", "일"]) & days["구분"].isin(["비공연일", "소규모 공연일"])] if wd in "토일" else b
    return b, ("참고: 주말 소규모 공연일(같은 요일 비공연일 없음)" if wd in "토일" else "같은 요일 비공연일(3일 미만)")

# ── 표 1: 요일별 시간대 평균 (시간대 자료: 5호선·8호선)
rows = []
for st, tb in hourly.items():
    for wd in "금토일":
        a = days[(days["요일"] == wd) & (days["구분"] == "대형 공연일")]; b, bname = base_days(wd)
        A, B = tb.reindex(a.index), tb.reindex(b.index)
        cols = HOURS + ["밤합계_20시이후"]
        rows.append([st, wd, "대형 공연일", len(a)] + [round(A[h].mean()) for h in cols])
        rows.append([st, wd, bname, len(b)] + [round(B[h].mean()) for h in cols])
        rows.append([st, wd, "차이", ""] + [round(A[h].mean() - B[h].mean()) for h in cols])
        rows.append([st, wd, "배율", ""] + [round(A[h].mean() / B[h].mean(), 2) if B[h].mean() else "" for h in cols])
t1 = pd.DataFrame(rows, columns=["역", "요일", "구분", "일수"] + HOURS + ["밤합계_20시이후"])
t1.to_csv(out / "table1_hourly_by_weekday.csv", index=False, encoding="utf-8-sig")

# ── 표 2: 요일별 하루 승차 평균 (일별 자료: 9호선 포함)
rows = []
for wd in "금토일":
    a = days[(days["요일"] == wd) & (days["구분"] == "대형 공연일")]; b, bname = base_days(wd)
    A, B = daily.reindex(a.index), daily.reindex(b.index)
    att = a["최대관람객수"].mean()
    for col in DCOLS + ["네 곳 합계"]:
        diff = A[col].mean() - B[col].mean()
        rows.append([wd, col, len(a), round(A[col].mean()), bname, len(b), round(B[col].mean()), round(diff), round(A[col].mean() / B[col].mean(), 2), round(att), round(diff / att, 3)])
t2 = pd.DataFrame(rows, columns=["요일", "역", "대형공연일_일수", "대형공연일_하루승차평균", "기준", "기준_일수", "기준_하루승차평균", "차이", "배율", "대형공연일_평균최대관람객수", "차이÷관람객수"])
t2.to_csv(out / "table2_daily_by_weekday.csv", index=False, encoding="utf-8-sig")

# ── 표 3: 대형 공연일별
rows = []
for d, r in days[days["구분"] == "대형 공연일"].iterrows():
    b, bname = base_days(r["요일"])
    hb = olp5.reindex(b.index).mean(); db = daily.reindex(b.index).mean()
    h = olp5.loc[d]; peak = max(NIGHT, key=lambda x: h[x] - hb[x])
    ex = daily.loc[d] - db
    rows.append([d, r["요일"], r["공연명"][:110], int(r["최대관람객수"]), int(r["마지막공연시간대"]), peak, int(h[peak]), round(hb[peak]),
                 int(h["밤합계_20시이후"]), round(hb["밤합계_20시이후"])] + [round(ex[x]) for x in DCOLS + ["네 곳 합계"]] + [round(ex["네 곳 합계"] / r["최대관람객수"], 3), bname, len(b)])
t3 = pd.DataFrame(rows, columns=["날짜", "요일", "공연명(올림픽공원 전체)", "최대관람객수", "마지막공연시간대", "올림픽공원5호선_승차가_가장_몰린_시간대", "그_시간대_승차", "그_시간대_기준평균",
                                 "올림픽공원5호선_20시이후_승차", "기준_20시이후_평균"] + [f"하루승차_초과_{x}" for x in DCOLS + ["네 곳 합계"]] + ["네곳_초과÷관람객수", "기준", "기준_일수"])
t3.to_csv(out / "table3_by_event_day.csv", index=False, encoding="utf-8-sig")

pd.set_option("display.width", 280, "display.max_rows", 200, "display.max_colwidth", 46)
print(pd.crosstab(days["요일"], days["구분"]).reindex(list(WD)).to_string()); print()
print(t1.to_string(index=False)); print(); print(t2.to_string(index=False)); print()
q = t3["네곳_초과÷관람객수"]
for wd in "금토일":
    s = q[t3["요일"] == wd]; print(wd, "네곳 초과÷관람객 n", len(s), "중앙값", round(s.median(), 3), "25~75%", round(s.quantile(.25), 3), round(s.quantile(.75), 3))
lag = t3.assign(band=t3["올림픽공원5호선_승차가_가장_몰린_시간대"].str[:2].replace({"24": "24"}).astype(int)); lag["지연"] = lag["band"] - lag["마지막공연시간대"]
print("마지막 공연 시간대 → 승차 최대 시간대 차이(시간):", lag["지연"].value_counts().sort_index().to_dict())
print("누락 의심일", len(sus)); print(sus.reset_index()[["날짜", "요일", "구분", "올림픽공원5호선_20시이후_최대시간대승차"]].to_string(index=False))
print("주말 참고 기준일:", [str(x) for x in base_days("토")[0].index])
