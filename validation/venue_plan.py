"""Concert inputs and matched comparisons of ordinary and staggered egress."""

import math
import re
from collections import Counter
from datetime import datetime, timedelta

if __package__:
    from . import ticket_layouts
else:
    import ticket_layouts

PROFILES = ("uniform", "centered")
COMPLIANCE = (0.5, 0.75, 1.0)
METRICS = ("최대줄_명", "대기열지속_초", "최장대기_초", "90%문통과_초")


def layout(spec, net, params):
    if not isinstance(spec, dict):
        raise ValueError("공연 입력은 JSON 객체여야 합니다.")
    title = spec.get("공연명")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("공연명이 필요합니다.")
    if any(c in title for c in "/\\\x00") or title in (".", ".."):
        raise ValueError("공연명에 경로 문자를 쓸 수 없습니다.")
    end = datetime.strptime(spec["예정종료_KST"], "%Y-%m-%d %H:%M")
    if end.strftime("%Y-%m-%d %H:%M") != spec["예정종료_KST"]:
        raise ValueError("예정종료_KST는 YYYY-MM-DD HH:MM 형식입니다.")
    if (
        spec.get("공연시작_KST")
        and datetime.strptime(spec["공연시작_KST"], "%Y-%m-%d %H:%M") >= end
    ):
        raise ValueError("공연시작_KST가 예정 종료보다 빨라야 합니다.")
    seats_by_section = Counter()
    for zone, n in net.zones.items():
        seats_by_section[zone.split("-")[1]] += n
    sections = set(seats_by_section)
    preset = None
    floor_estimate = None
    if "예매배치ID" in spec:
        show_day = datetime.fromisoformat(spec.get("공연시작_KST", spec["예정종료_KST"])).date()
        preset = ticket_layouts.available(ticket_layouts.read_catalog(), spec["예매배치ID"], show_day)
        if not preset:
            raise ValueError("회차와 일치하는 공연 전 예매배치ID가 없습니다.")
        permitted = {f"S{n:02d}" for n in preset.lower | preset.upper}
        sold = spec.get("판매좌석", {k: int(seats_by_section[k]) for k in sorted(permitted)})
        if not isinstance(sold, dict) or set(sold) - permitted - {"BOX", "ACC"}:
            raise ValueError("예매도에서 판매가 확인된 고정석 구역을 입력하세요.")
        if spec.get("플로어"):
            if "플로어_예상인원" in spec or set(spec["플로어"]) - set(preset.blocks):
                raise ValueError("예매도 블록별 좌석과 위치 또는 플로어_예상인원 중 하나가 필요합니다.")
        else:
            floor_estimate = spec.get("플로어_예상인원")
            if type(floor_estimate) is not int or floor_estimate < 0:
                raise ValueError("배치도만으로 인원을 알 수 없어 플로어_예상인원이 필요합니다.")
    else:
        sold = spec["판매좌석"]
    blocks = spec.get("플로어", {})
    if (
        not isinstance(sold, dict)
        or not isinstance(blocks, dict)
        or set(sold) - sections
    ):
        raise ValueError(
            "판매좌석에는 좌석 자료에 있는 구역별 판매 좌석 수를 입력하세요."
        )

    def seats(n):
        if type(n) is not int or n < 0:
            raise ValueError("좌석 수는 0 이상의 정수입니다.")
        return n

    capacity = sum(seats(n) for n in sold.values())
    if any(n > seats_by_section[k] for k, n in sold.items()):
        raise ValueError("고정석 구역의 판매 좌석이 해당 구역 좌석 수를 초과합니다.")
    for block, item in blocks.items():
        if (
            not isinstance(item, dict)
            or not re.fullmatch(r"[\w-]+", block)
            or block in sections
        ):
            raise ValueError("플로어 블록 입력을 확인하세요.")
        capacity += seats(item["좌석"])
        position = item.get("위치")
        size = item.get("크기", [0, 0])
        for pair in (position, size):
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not all(type(n) in (int, float) and math.isfinite(n) for n in pair)
            ):
                raise ValueError("플로어 위치·크기는 미터 단위의 수 두 개입니다.")
        if min(size) < 0:
            raise ValueError("플로어 크기는 0 이상입니다.")
    audience = seats(spec["예상관객_명"])
    if floor_estimate is not None:
        if floor_estimate > audience or audience - floor_estimate > capacity:
            raise ValueError("플로어와 고정석 예상 관객 수를 확인하세요.")
        sold = {k: n * (audience - floor_estimate) / capacity for k, n in sold.items()} if capacity else {}
        capacity += floor_estimate
    if not 0 < audience <= capacity:
        raise ValueError(
            "예상 관객 수는 판매 좌석과 플로어 좌석 합계 이내로 입력하세요."
        )
    span = spec.get("출발범위_분", [0, 38])
    delays = spec.get("시차_분", {"Z3-": 5})
    if (
        not isinstance(span, list)
        or len(span) != 2
        or not all(type(n) is int for n in span)
        or not 0 <= span[0] <= span[1]
    ):
        raise ValueError("출발범위_분은 0 이상의 시작·끝 분입니다.")
    if (
        not isinstance(delays, dict)
        or set(delays) - {"Z1-", "Z2-", "Z3-"}
        or not all(type(n) in (int, float) and 0 <= n < 360 and (2 * n) % 1 == 0 for n in delays.values())
    ):
        raise ValueError("시차_분은 층별로 0 이상의 0.5분 단위입니다.")
    mode = spec.get("시차_방식", "개별지연")
    if mode not in ("개별지연", "안내방송"):
        raise ValueError("시차_방식은 개별지연 또는 안내방송입니다.")
    step = spec.get("계산간격_초", params["dt_s"])
    if type(step) not in (int, float) or step not in (1, 5):
        raise ValueError("계산간격_초는 1 또는 5입니다.")
    last_cue = max(delays.values(), default=0)
    last_departure = max(span[1], last_cue) if mode == "안내방송" else span[1] + last_cue
    if last_departure >= 360:
        raise ValueError("출발 시각은 모델의 6시간 계산 범위 안이어야 합니다.")
    return (
        end,
        {
            "구역_인원": sold,
            **({"예매배치ID": preset.key, "플로어유형": preset.mode} if preset else {}),
            **({"플로어_인원": floor_estimate} if floor_estimate is not None else {}),
            "제외_구역": sorted(sections - set(sold)),
            "플로어": blocks,
            "관객_수": audience,
            "닫는_문": params["scenarios"]["S0"].get("닫는_문", []),
            "premove_min": span,
            "시차_방식": mode,
        },
        delays,
    )


def metrics(res):
    return dict(
        zip(
            METRICS,
            (
                math.floor(max(res.max_queue.values(), default=0) + 0.5),
                res.queue_duration_s,
                max(res.max_wait_s.values(), default=0),
                res.t90_s,
            ),
        )
    )


def compare(simulate, net, params, scenario, delays, base_results=None):
    rows = []
    for profile in PROFILES:
        sc = {**scenario, "premove_profile": profile, "구역_출발_지연_분": {}}
        base = (base_results or {}).get(profile)
        if base is None:
            base = metrics(simulate(net, params, sc))
        for follow in COMPLIANCE:
            changed = metrics(
                simulate(
                    net,
                    params,
                    {**sc, "구역_출발_지연_분": delays, "시차_안내_준수율": follow},
                )
            )
            rows.append(
                {
                    "출발분포": profile,
                    "준수율": follow,
                    "기본": base,
                    "시차": changed,
                    "차이": {k: changed[k] - base[k] for k in METRICS},
                }
            )
    counts = {
        k: {
            label: sum(test(r["차이"][k]) for r in rows)
            for label, test in (
                ("감소", lambda x: x < 0),
                ("동일", lambda x: x == 0),
                ("증가", lambda x: x > 0),
            )
        }
        for k in METRICS
    }
    return {"시차_분": delays, "시차_방식": scenario.get("시차_방식", "개별지연"),
            "계산간격_초": params["dt_s"], "조건별": rows, "지표별_조건수": counts}


def clock_intervals(end, summary):
    def band(interval):
        return [
            (end + timedelta(minutes=n)).strftime("%Y-%m-%d %H:%M") for n in interval
        ]

    return {
        k.replace("_분", "_KST"): band(summary[k])
        for k in ("50%_구간_분", "90%_구간_분")
    } | {
        "최대5분_구간_KST": [band(interval) for interval in summary["최대5분_구간_분"]]
    }
