import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    from . import evaluate_unseen_hourly as hourly, unseen_artist as park
except ImportError:
    import evaluate_unseen_hourly as hourly
    import unseen_artist as park


class UnseenArtistTests(unittest.TestCase):
    def test_holdout_does_not_open_excluded_artists_or_tours_observations(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.csv"
            rows = [
                {"회차": "다른 투어", "가수": "Cho Yong Pil", "투어ID": "OLD", "관측CSV": "absent.csv"},
                {"회차": "합동 공연", "가수": "다른 표기", "투어ID": "PF301499", "관측CSV": "absent.csv"},
            ]
            park.write_rows(path, rows)
            self.assertEqual(
                park.load_sessions(path, exclude_artist="조용필", exclude_tour="pf301499"), []
            )

    def test_excludes_alias_tour_future_and_weights_artists(self):
        now = datetime(2026, 11, 28)

        def show(artist, tour, m, available=now):
            return dict(
                artist=artist,
                tour=tour,
                marks=[m] * 10,
                available=available,
                show=f"{artist}{m}",
            )

        data = [
            show("Old", "1", 20),
            show("Old", "2", 30),
            show("Other", "3", 55),
            show(" TARGET ", "4", 8),
            show("alias", "new", 10),
            show("future", "5", 80, now + timedelta(days=1)),
        ]
        marks, ranges, used = park.fit(data, "target", "NEW", now)
        self.assertEqual(marks[0], 40)
        self.assertEqual(ranges[0], (25, 55))
        self.assertEqual(len(used), 3)

    def test_missing_observation_does_not_generate_label(self):
        original = park.read_observations(park.DATA / "1122_로이킴_검증구간.csv")
        end = datetime(2026, 11, 22, 20)
        self.assertAlmostEqual(park.observe(original, end)[8], 43.25)
        with self.assertRaisesRegex(ValueError, "누락"):
            park.observe(original[:8] + original[9:], end)

    def test_forecast_score_separates_end_time_error(self):
        points = park.read_observations(park.DATA / "1122_로이킴_검증구간.csv")
        frozen = {
            "예정시작_KST": "2026-11-22 17:00",
            "예정종료_KST": "2026-11-22 19:45",
            "생성_KST": "2026-11-21 21:00",
            "가수": "로이킴",
            "분위별예측": [
                {"순감소율": q, "종료후_분": m, "예상_KST": t}
                for q, m, t in [
                    (0.5, 25, "2026-11-22 20:10"),
                    (0.9, 40, "2026-11-22 20:25"),
                ]
            ],
        }
        for r in park.score(frozen, points, datetime(2026, 11, 22, 20)):
            self.assertAlmostEqual(r["시계시각오차_분"] - r["종료후경과오차_분"], -15)

    def test_hourly_training_embargo_and_group_spillover(self):
        dates = [date(2025, 5, i) for i in range(1, 12)]
        labels = {dates[1]: "target", dates[5]: None, dates[3]: "other"}
        self.assertEqual(
            hourly.train_days(dates, dates[9], labels, "target"),
            {dates[i] for i in (0, 3, 4, 7, 8)},
        )

    def test_no_end_feature_for_unpublished_notice(self):
        r = dict(
            장소="KSPO DOME",
            전날까지등록="0",
            공지_소요시간="약 3시간",
            KSPO_시작시각="17:00",
            날짜="2025-04-01",
        )
        self.assertFalse(hourly.planned_ends([r]))
        r.update(전날까지등록="1", 공지_소요시간="총 120분 예정 (인터미션 없음)")
        self.assertEqual(hourly.planned_ends([r])[date(2025, 4, 1)], [19.0])
