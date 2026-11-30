from datetime import date, timedelta

import numpy as np
import pytest

from validation import evaluate_unseen_hourly as hourly
from validation import standing_population as study
from validation import ticket_layouts as seats
from validation.evaluate_ticket_layouts import training_pool


def test_ticket_date_and_show_must_match_and_broadcast_cannot_fill_a_venue_end():
    tickets = seats.standing_schedule()
    assert len(tickets) == 15
    confirmed = [d for d, r in tickets.items() if r["현장공지_러닝타임_분"]]
    assert len(confirmed) == 3
    for day, ticket in tickets.items():
        notice = dict(
            장소="KSPO DOME",
            전날까지등록="1",
            날짜=str(day),
            행사ID=ticket["행사ID"],
            공지_소요시간="",
            KSPO_시작시각=ticket["예매시작_KST"],
        )
        starts = hourly.parse_starts(ticket["예매시작_KST"])
        result = hourly.planned_ends([notice])
        if day in confirmed:
            assert result[day] == [starts[0] + 2.5]
        else:
            assert day not in result
        assert not hourly.planned_ends([notice | {"행사ID": "another"}])
        assert not hourly.planned_ends([notice | {"전날까지등록": "0"}])
        assert not hourly.planned_ends([notice | {"KSPO_시작시각": "01:00"}])
    sh = tickets[date(2025, 5, 25)]
    assert (study.BROADCAST, 21.0) in list(study.anchors(sh, 17 + 25 / 60))
    assert study.OFFICIAL not in dict(study.anchors(sh, 17 + 25 / 60))


def test_midnight_interpolation_and_peak_only_use_complete_intervals():
    d = date(2025, 7, 25)
    dates = [d] * 24 + [d + timedelta(days=1)] * 24
    hours = list(range(24)) * 2
    night = study.night_indices(dates, hours)
    assert night == {d: list(range(17, 28))}
    assert not study.night_indices(dates[:-22], hours[:-22])  # missing next-day 02, 03
    obs = np.array([150, 150, 150, 150, 150, 50, 45, 25, 21, 0, 0.0])
    pred = obs + 100
    result = study.window_scores(obs, pred, 21.5)
    assert result["관측_3시간순감소_명"] == 77.0  # mean(150,50) - mean(25,21)
    assert result["관측_감소피크"] == "23–00시"
    assert result[study.PEAK] == result[study.NET] == result[study.CHANGE] == 0
    assert study.window_scores(obs, -obs, 21.5)[study.PEAK] is None
    with pytest.raises(ValueError):
        study.window_scores(obs, pred, 24.5)


def test_holdout_blocks_artist_alias_and_tour_even_with_different_performer_label():
    d = date(2025, 7, 26)
    days = [d - timedelta(days=i) for i in (100, 99, 98, 85, 80, 79, 70, 1, 0)]
    labels = {
        days[0]: "boynextdoor",
        days[4]: "joint",
        days[6]: "other",
        d: "boynextdoor",
    }
    keys = dict.fromkeys(days, "")
    keys.update({days[0]: "old", days[4]: "tour", days[6]: "unrelated", d: "tour"})
    pool = training_pool(set(days), d - timedelta(days=30), labels, keys, d)
    assert pool == {days[2], days[3], days[6]}
    assert study.artist_calendar(
        [{"날짜": str(days[3]), "공연명": "BOYNEXTDOOR FANMEETING"}], "boynextdoor"
    ) == {days[3]}
