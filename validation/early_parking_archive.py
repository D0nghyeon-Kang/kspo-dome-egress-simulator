"""Audit the 22 licensed monthly releases without exporting vehicle identifiers."""

import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.csv as pc

from . import select_encore as model

OUT = model.EARLY_PARKING
COLS = [
    "DAY_ORD_VALUE",
    "VHCLE_IDNTF_HASHCD_VALUE",
    "ENTVHCL_DT",
    "ENTVHCL_DOOR_NM",
    "LVVHCL_DT",
    "LVVHCL_DOOR_NM",
]
MOVEMENT = COLS[2:]


def save(frame, name):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def audit(downloads):
    catalogue = pd.read_csv(model.EARLY / "차량_공개상품목록.csv", dtype=str)
    assert len(catalogue) == catalogue.표기연월.nunique() == 22
    OUT.mkdir(parents=True, exist_ok=True)
    daily_files, file_info, comparisons = [], [], []
    grid = pd.date_range("2022-01-01", "2024-01-01", inclusive="left", freq="5min")
    bins = pd.DataFrame(0, index=grid, columns=["입차", "출차"], dtype="int64")
    with TemporaryDirectory() as folder:
        tmp = Path(folder)
        for item in catalogue.itertuples():
            ym = item.표기연월
            path = downloads / f"KS_OLPARK_VHCLE_USE_STTUS_{ym}.csv"
            with path.open("rb") as fp:
                digest = hashlib.file_digest(fp, "sha256").hexdigest()
            with path.open("rb") as fp:
                table = pc.read_csv(
                    fp,
                    convert_options=pc.ConvertOptions(
                        column_types={col: pa.string() for col in COLS}
                    ),
                )
            if table.column_names != COLS:
                raise ValueError(f"{ym}: unexpected schema")
            df = table.to_pandas(types_mapper=pd.ArrowDtype)
            missing = df.isna() | df.eq("")
            target = df[COLS[0]].str[:4].isin(["2022", "2023"])
            if missing.loc[target].any().any():
                raise ValueError(f"{ym}: missing fields")
            enter, leave = [
                pd.to_datetime(df[col].replace("", pd.NA), format="%Y-%m-%d %H:%M:%S")
                for col in (COLS[2], COLS[4])
            ]
            if (
                not np.array_equal(df.iloc[:, 0], df.iloc[:, 2].str[:10])
                or (leave < enter).any()
            ):
                raise ValueError(f"{ym}: invalid admission date or exit clock")
            for label, dates in [("입차", enter), ("출차", leave)]:
                counts = (
                    dates.dt.normalize()
                    .value_counts()
                    .rename_axis("날짜")
                    .reset_index(name="원본행")
                )
                counts["표기연월"], counts["기준"] = ym, label
                daily_files.append(counts)
            file_info.append(
                dict(
                    표기연월=ym,
                    바이트=path.stat().st_size,
                    SHA256=digest,
                    원본행=len(df),
                    결측포함행=int(missing.any(axis=1).sum()),
                    실제입차월="|".join(sorted(df.iloc[:, 0].str[:7].unique())),
                    입차최초=enter.min(),
                    입차최종=enter.max(),
                    출차최초=leave.min(),
                    출차최종=leave.max(),
                )
            )
            for month, group in df.groupby(df.iloc[:, 0].str[:7]):
                group.to_parquet(tmp / f"{month}_{ym}.parquet", index=False)
        months = sorted({p.name[:7] for p in tmp.iterdir()})
        for month in months:
            paths = sorted(
                tmp.glob(f"{month}_*.parquet"),
                key=lambda p: (p.stem[8:] != month.replace("-", ""), p.stem),
            )
            accepted = None
            for path in paths:
                release = path.stem[8:]
                raw = pd.read_parquet(path)
                group = raw.drop_duplicates()
                intra = len(raw) - len(group)
                exact = equivalents = 0
                if accepted is None:
                    accepted, new = group, len(group)
                else:
                    # IDs can differ between releases. Only equate two anonymisations
                    # if the entire month's sorted movement multisets (including multiplicity) match.
                    left = accepted[MOVEMENT].sort_values(MOVEMENT, ignore_index=True)
                    right = group[MOVEMENT].sort_values(MOVEMENT, ignore_index=True)
                    joined = pd.concat(
                        [accepted, group], ignore_index=True
                    ).drop_duplicates()
                    exact = len(accepted) + len(group) - len(joined)
                    if left.equals(right):
                        equivalents, new = len(group) - exact, 0
                    else:
                        extra = group.merge(
                            accepted, on=COLS, how="left", indicator=True
                        ).query('_merge == "left_only"')
                        if len(
                            extra.merge(
                                accepted[MOVEMENT].drop_duplicates(), on=MOVEMENT
                            )
                        ):
                            raise ValueError(
                                f"{month} {release}: partial overlap with different identifiers"
                            )
                        new, accepted = len(joined) - len(accepted), joined
                comparisons.append(
                    dict(
                        표기연월=release,
                        실제입차월=month,
                        원본행=len(raw),
                        파일내동일행=intra,
                        파일간동일행=exact,
                        식별자다른동일월재수록=equivalents,
                        신규행=new,
                        학습대상연도=month[:4] in {"2022", "2023"},
                    )
                )
            if month[:4] not in {"2022", "2023"}:
                continue
            for label, col in [("입차", COLS[2]), ("출차", COLS[4])]:
                counts = pd.to_datetime(accepted[col]).dt.floor("5min").value_counts()
                ix = bins.index.intersection(counts.index)
                bins.loc[ix, label] += counts.loc[ix].to_numpy()
    checks = pd.DataFrame(comparisons)
    sums = checks.groupby("표기연월")[
        ["파일내동일행", "파일간동일행", "식별자다른동일월재수록", "신규행"]
    ].sum()
    manifest = pd.DataFrame(file_info).join(sums, on="표기연월")
    assert manifest.원본행.eq(manifest[sums.columns].sum(axis=1)).all()
    save(manifest, "원본22개_실제수록범위.csv")
    save(checks, "실제월별_원본중복.csv")
    save(
        pd.concat(daily_files).sort_values(["표기연월", "기준", "날짜"]),
        "원본별_실제입출차일.csv",
    )
    days = bins.resample("D").sum()
    assert days.입차.sum() == checks.loc[checks.학습대상연도, "신규행"].sum()
    known = days.입차.gt(0)
    bins["입차기준일수록"] = known.reindex(bins.index.normalize()).to_numpy()
    bins["입차"] = bins.입차.astype("Int64").where(bins.입차기준일수록)
    bins["출차"] = bins.출차.astype("Int64").where(bins.입차기준일수록 | bins.출차.gt(0))
    bins.index.name = "시각_KST"
    bins.to_csv(OUT / "차량_5분_2022_2023.csv.gz", encoding="utf-8-sig")
    days["입차일상태"] = np.where(known, "수록", "미확인")
    days.loc[~known, "입차"] = np.nan
    days["출차"] = days.출차.where(known | days.출차.gt(0))
    save(days.rename_axis("날짜").reset_index(), "입차일기준_730일.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, default=Path.home() / "Downloads")
    audit(parser.parse_args().downloads)
