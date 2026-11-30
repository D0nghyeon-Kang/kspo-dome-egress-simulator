import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

if __package__:
    from . import select_encore as m
else:
    import select_encore as m


class SelectionTests(unittest.TestCase):
    def test_decision_and_independent_total(self):
        base = np.array([3.0, 1.0])
        delayed = base[::-1]
        w = np.array([0.5, 0.5])
        peaks = np.array([5, 5])
        self.assertTrue(m.decision(base, delayed, peaks, w, 0.6)[0])
        self.assertFalse(m.decision(base, delayed, peaks, w, 0.4)[0])
        self.assertFalse(m.decision(base, delayed, peaks * 0, w, 0.6)[0])
        res = m.scale_to_total(delayed, 97)
        self.assertAlmostEqual(res.sum(), 97)
        self.assertEqual(np.argmax(res), np.argmax(delayed))

    def test_predictions_ignore_december_counts(self):
        real_read = pd.read_csv

        def alter(file, *args, **kwargs):
            df = real_read(file, *args, **kwargs)
            if Path(file).name == "검증_관측과예측.csv":
                df["관측출차_대"] = 0
            if Path(file).name == "차량_5분_2024_2025.csv.gz":
                df.loc[df.index >= m.b.CUT, "출차"] = 0
            if Path(file).name == "encore_evidence_december_2025.csv":
                self.fail("12월 종료 후기 접근")
            return df

        with TemporaryDirectory() as temp, patch.object(m, "OUT", Path(temp)):
            m.backtest()
            files = ["사전예측.csv", "회차별_선택근거.csv"]
            expected = [(m.OUT / file).read_bytes() for file in files]
            with patch.object(pd, "read_csv", side_effect=alter):
                m.backtest()
            self.assertEqual(expected, [(m.OUT / file).read_bytes() for file in files])

    def test_chronology_identity_and_cli(self):
        data = m.ParkingData()
        day = "2025-10-31"
        row = data.train.loc[day]
        pred, audit = data.predict(day, row, data.background(day))
        for table, field in [(data.train, "학습일"), (data.end_records, "종료근거일")]:
            subset = table.loc[audit[field].split("|")]
            self.assertTrue((subset.index < day).all())
            self.assertFalse(subset.가수ID.eq(row.가수ID).any())
            self.assertFalse(subset.투어ID.eq(row.투어ID).any())
        hold = "2025-12-26"
        actual = data.test.loc[hold]
        meta = data.meta.loc[hold]
        inputs = dict(
            공연일=hold,
            가수ID=actual.가수ID,
            투어ID=actual.투어ID,
            공연명=meta.공연명,
            시작_KST="19:30",
            러닝타임=120,
            주변행사수=3,
            공휴일=False,
            기온_전날예보=actual.기온_전날예보,
            강수_전날예보=actual.강수_전날예보,
        )
        with TemporaryDirectory() as temp:
            src = Path(temp) / "in.json"
            out = Path(temp) / "out.json"
            src.write_text(json.dumps(inputs))
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    m.__file__,
                    "--show",
                    str(src),
                    "--legacy",
                    "--out",
                    str(out),
                ],
                check=True,
            )
            result = json.loads(out.read_text())
        ref, _ = data.predict(hold, actual, data.background(hold))
        np.testing.assert_allclose(result["5분출차_대"], ref[m.JOINT])
        np.testing.assert_allclose(np.sum(pred[m.JOINT]), audit["독립3시간총량_대"])

    def test_early_history_changes_training_without_admitting_holdout_or_blocking_midnight(
        self,
    ):
        day = "2025-12-26"
        original = m.ParkingData()
        augmented = m.ParkingData((2022, 2023), early_shape=True)
        added = augmented.train.index.difference(original.train.index)
        self.assertEqual(set(added.str[:4]), {"2022", "2023"})
        self.assertTrue(augmented.curves.loc[added].notna().all().all())
        self.assertFalse(
            augmented.train.loc[added, "가수ID"].isin(augmented.test.가수ID).any()
        )
        self.assertFalse(
            augmented.train.loc[added, "투어ID"].isin(augmented.test.투어ID).any()
        )
        old, audit_old = original.predict(
            day, original.test.loc[day], original.background(day)
        )
        new, audit_new = augmented.predict(
            day, augmented.test.loc[day], augmented.background(day)
        )
        self.assertEqual(audit_new["형상학습일"] - audit_old["형상학습일"], len(added))
        self.assertEqual(audit_new["출차참조일"] - audit_old["출차참조일"], len(added))
        self.assertEqual(len(new[m.JOINT]), 36)
        self.assertAlmostEqual(new[m.JOINT].sum(), audit_new["독립3시간총량_대"])
        self.assertFalse(np.allclose(new[m.JOINT], old[m.JOINT]))

    def test_prior_year_match_by_tour_alias_or_artist_only(self):
        data = m.ParkingData((2022, 2023), returning_history=True)
        day = "2025-12-26"
        target = data.test.loc[day].copy()
        # Also test an explicitly supplied KOPIS production ID with a different headliner.
        target["투어ID"] = "PF246107"
        rows = data.train.loc[["2024-09-27", "2023-09-02", "2023-11-10"]].copy()
        same_year = rows.iloc[:1].copy()
        same_year.index = ["2025-05-01"]
        frame = pd.concat([rows, same_year])
        same, tour = data.matches(frame, target)
        self.assertEqual(list(same), [True, True, False, False])
        self.assertEqual(list(tour), [True, False, False, False])
        # Same identity in the current year stays excluded in both the inner and outer folds.
        frame.loc["2025-05-01", "가수ID"] = target.가수ID
        self.assertFalse(data.admissible(frame, day, target).iloc[-1])
        f, audit = data.artist_prediction(
            rows, target, day, data.background(day), np.ones(36)
        )
        self.assertEqual(audit["직접참조일"], "2024-09-27")
        self.assertEqual(audit["이전연도_같은가수일"], "2023-09-02")
        self.assertTrue(np.isfinite(f).all() and (f >= 0).all())

    def test_returning_history_cli_and_no_history_fallback(self):
        data = m.ParkingData((2022, 2023), returning_history=True)
        day = "2025-12-26"
        target = data.test.loc[day]
        meta = data.meta.loc[day]
        params = dict(
            공연일=day,
            가수ID="Sung Si Kyung",
            투어ID=target.투어ID,
            공연명=meta.공연명,
            시작_KST="19:30",
            러닝타임=120,
            주변행사수=int(target.주변행사수),
            공휴일=False,
            기온_전날예보=target.기온_전날예보,
            강수_전날예보=target.강수_전날예보,
        )
        with TemporaryDirectory() as temp:
            src, out = Path(temp) / "in.json", Path(temp) / "out.json"
            src.write_text(json.dumps(params))
            subprocess.run(
                [
                    sys.executable,
                    m.__file__,
                    "--show",
                    str(src),
                    "--out",
                    str(out),
                    "--returning-history",
                ],
                check=True,
            )
            result = json.loads(out.read_text())
        curves, audit = data.predict(day, target, data.background(day))
        np.testing.assert_allclose(curves[m.ARTIST_CURVE], result["5분출차_대"])
        self.assertEqual(audit["이전연도_같은투어일"], "")
        self.assertEqual(len(audit["직접참조일"].split("|")), 7)
        day = "2025-12-13"
        curves, audit = data.predict(day, data.test.loc[day], data.background(day))
        self.assertFalse(audit["직접참조일"])
        np.testing.assert_array_equal(curves[m.JOINT], curves[m.ARTIST_CURVE])
