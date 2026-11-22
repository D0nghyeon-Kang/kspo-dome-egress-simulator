"""다른 수집기(팀원 개인 수집기 등)의 jsonl을 우리 CSV 형식으로 바꾸고, 같은 공연의 우리 CSV와 합칩니다.

- 원본 jsonl은 data/raw/population/external/<출처>/ 에 그대로 둡니다.
- 같은 ppltn_time(데이터 기준 시각)이 여러 번 있으면 먼저 받은 값 하나만 남깁니다.
- 두 출처의 같은 시각 값이 다르면 경고만 출력하고 우리 수집값을 우선합니다.

사용법
  python3 collector/merge_external.py --out data/raw/population/1120_로이킴.csv \\
      --external data/raw/population/external/uiseok/nov20-early.jsonl data/raw/population/external/uiseok/nov20-late.jsonl \\
      [--ours data/raw/population/1120_test.csv] --source uiseok
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from collect import CSV_FIELDS

RAW_KEYS = {
    "congest_lvl": "AREA_CONGEST_LVL",
    "male_rate": "MALE_PPLTN_RATE",
    "female_rate": "FEMALE_PPLTN_RATE",
    "rate_0": "PPLTN_RATE_0",
    "rate_10": "PPLTN_RATE_10",
    "rate_20": "PPLTN_RATE_20",
    "rate_30": "PPLTN_RATE_30",
    "rate_40": "PPLTN_RATE_40",
    "rate_50": "PPLTN_RATE_50",
    "rate_60": "PPLTN_RATE_60",
    "rate_70": "PPLTN_RATE_70",
    "resnt_rate": "RESNT_PPLTN_RATE",
    "non_resnt_rate": "NON_RESNT_PPLTN_RATE",
    "replace_yn": "REPLACE_YN",
}


def from_external(path: Path, source: str) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        raw = r.get("raw") or {}
        row = {f: "" for f in CSV_FIELDS}
        row.update(
            fetched_at_kst=r.get("received_at_KST", "")[:19].replace("T", " "),
            ppltn_time=r.get("PPLTN_TIME", "")[:16].replace("T", " "),
            area_cd=raw.get("AREA_CD", ""),
            area_nm=r.get("AREA_NM", ""),
            ppltn_min=r.get("AREA_PPLTN_MIN", ""),
            ppltn_max=r.get("AREA_PPLTN_MAX", ""),
            result_code="",
            status=f"ok:{source}",
        )
        for k, src in RAW_KEYS.items():
            row[k] = raw.get(src, "")
        rows.append(row)
    return rows


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--external", nargs="+", required=True)
    ap.add_argument("--ours", help="같은 공연의 우리 수집 CSV (있으면 우선)")
    ap.add_argument("--source", default="external")
    a = ap.parse_args()

    by_time: dict[str, dict] = {}
    ours = read_csv(Path(a.ours)) if a.ours else []
    for row in ours:
        if row.get("status") == "ok" and row.get("ppltn_time"):
            by_time.setdefault(row["ppltn_time"][:16], row)
    n_ours = len(by_time)
    conflicts = 0
    for p in a.external:
        for row in from_external(Path(p), a.source):
            t = row["ppltn_time"]
            if not t:
                continue
            if t in by_time:
                old = by_time[t]
                if (old["ppltn_min"], old["ppltn_max"]) != (str(row["ppltn_min"]), str(row["ppltn_max"])) and old["status"] == "ok":
                    conflicts += 1
                    print(f"경고: {t} 값이 다름 (우리 {old['ppltn_min']}~{old['ppltn_max']}, {a.source} {row['ppltn_min']}~{row['ppltn_max']})")
                continue
            by_time[t] = row
    out = sorted(by_time.values(), key=lambda r: r["ppltn_time"])
    # compare_population.py는 status == ok 만 읽으므로 출처 표시는 source 열로 옮깁니다.
    fields = CSV_FIELDS + ["source"]
    with Path(a.out).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in out:
            src = r["status"].split(":", 1)[1] if r["status"].startswith("ok:") else "ours"
            w.writerow({**{k: r.get(k, "") for k in CSV_FIELDS}, "status": "ok", "source": src})
    print(f"{a.out}: {len(out)}개 시각 (우리 {n_ours}, {a.source} 추가 {len(out) - n_ours}, 값 다름 {conflicts}), {out[0]['ppltn_time']} ~ {out[-1]['ppltn_time']}")


if __name__ == "__main__":
    main()
