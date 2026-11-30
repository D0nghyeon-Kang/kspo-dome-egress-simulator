import unittest
from datetime import datetime

if __package__:
    from . import unseen_artist as u, nearby_egress as n, evaluate_unseen_tail as replay
else:
    import unseen_artist as u
    import nearby_egress as n
    import evaluate_unseen_tail as replay


class TailTransferTests(unittest.TestCase):
    def setUp(self):
        self.sessions = u.load_sessions(u.HISTORY)
        self.ref = u.records(n.REFERENCE)
        self.cal = n.calendar()
        self.target = self.sessions[-1]

    def test_target_outcomes_never_enter_prediction_including_alias_and_alternate_tour(
        self,
    ):
        s = self.target

        def fit(history, ref):
            return n.predict(
                history,
                "Cho Yong-pil",
                s["tour"],
                s["start"],
                s["end"],
                s["start"],
                self.cal,
                ref,
            )

        original = fit(self.sessions, self.ref)
        forbidden = [
            dict(
                s,
                artist="조용필과 위대한 탄생",
                tour="다른투어",
                show="다른회차",
                available=s["start"],
                marks=None,
            ),
            dict(
                s, artist="공동명의", show="공동공연", available=s["start"], marks=None
            ),
            dict(
                self.sessions[0],
                available=datetime(2026, 12, 1),
                show="미래",
                marks=None,
            ),
        ]
        refs = self.ref + [
            dict(
                self.ref[0], 가수="조용필", 투어ID="다른투어", 출차급증90_분="INVALID"
            ),
            dict(self.ref[0], 가수="별칭", 투어ID=s["tour"], 출차급증90_분="INVALID"),
        ]
        self.assertEqual(fit(self.sessions + forbidden, refs), original)
        self.assertEqual(original[2], ["1121_로이킴", "1122_로이킴"])

    def test_reference_is_one_vote_per_artist_and_honors_date(self):
        row = dict(
            공연일="2025-09-06",
            가수="A",
            투어ID="X",
            출차급증50_분="20",
            출차급증90_분="40",
        )
        long = dict(row, 가수="B", 투어ID="Y", 출차급증90_분="60")
        self.assertEqual(n.reference_duration([row] * 6 + [long]), 30)
        self.assertEqual(
            n.eligible_reference([row], "B", "Y", datetime(2026, 11, 20)), []
        )
        self.assertEqual(n.eligible_reference([row], "A", "new", None), [])
        marks = list(range(5, 55, 5))
        self.assertEqual(n.pool_tail(marks, 40, 1)[8], 55)
        self.assertEqual(n.pool_tail(marks, 40, 3)[8], 50)

    def test_early_thresholds_preserved_and_no_false_overlap(self):
        s = self.target
        base = u.fit(self.sessions, s["artist"], s["tour"], None)[0]
        for delta in (-30, 0, 30):
            marks = n.predict(
                self.sessions,
                s["artist"],
                s["tour"],
                s["start"],
                s["end"],
                None,
                n.calendar(assumed_duration_delta=delta),
                self.ref,
            )[0]
            self.assertEqual(marks[:5], base[:5])
            self.assertTrue(all(0 <= x <= y <= 90 for x, y in zip(marks, marks[1:])))
        self.assertEqual(n.mixture(base, [(-200, 0.2), (100, 0.2)]), base)
        self.assertEqual(n.transfer(s, base, None, s["end"], self.cal), base)

    def test_real_holdout_matches_clock_and_curve_conventions(self):
        targets = list(replay.cases(self.sessions))
        self.assertEqual(sum(c[0] == replay.CONFIRMED for c in targets), 3)
        case = next(c for c in targets if c[0] == replay.SCHEDULED)
        baseline, adjusted = replay.score_pair(self.sessions, case, self.cal, self.ref)
        self.assertAlmostEqual(baseline["90_시각오차_분"], -20.875)
        self.assertAlmostEqual(baseline["5분곡선_MAE_pctp"], 15.69963, places=4)
        self.assertEqual(baseline["50_시각오차_분"], adjusted["50_시각오차_분"])
        self.assertNotIn("1128", adjusted["인구학습회차"])
        self.assertEqual(u.fraction([10] * 10, -15), 0)
