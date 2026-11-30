"""같은 검증 결과에서 공연별 곡선과 읽을 수 있는 요약을 생성한다."""

from collections import Counter

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np


def plot(path, rows, styles, ko_title):
    dates = sorted({r["공연일"] for r in rows})
    font = next(
        (
            name
            for name in (
                "AppleGothic",
                "Noto Sans CJK KR",
                "Malgun Gothic",
                "NanumGothic",
            )
            if name in {f.name for f in font_manager.fontManager.ttflist}
        ),
        None,
    )
    ko = bool(font)
    ymax = 1.08 * max(r[style[0]] for r in rows for style in styles)
    with plt.rc_context(
        {"font.family": font or "DejaVu Sans", "axes.unicode_minus": False}
    ):
        fig, grid = plt.subplots(
            (len(dates) + 1) // 2,
            2,
            figsize=(10, 2.4 * ((len(dates) + 1) // 2) + 1.2),
            sharex=True,
            sharey=True,
            squeeze=False,
        )
        axes = grid.ravel()
        for ax, day in zip(axes, dates):
            sample = [r for r in rows if r["공연일"] == day]
            for col, korean, english, color, style, width in styles:
                ax.stairs(
                    [r[col] for r in sample],
                    np.arange(0, 181, 5),
                    baseline=None,
                    color=color,
                    linestyle=style,
                    linewidth=width,
                    label=korean if ko else english,
                )
            ax.set_title(
                f"{day:%m/%d}   {sample[0]['공연명'].split(':')[0][:24]}",
                loc="left",
                fontsize=11,
            )
            ax.set_xlim(0, 180)
            ax.set_ylim(0, ymax)
            ax.set_xticks([0, 30, 60, 90, 120, 150, 180])
            ax.tick_params(labelbottom=True)
            ax.grid(axis="y", alpha=0.18)
            ax.spines[["top", "right"]].set_visible(False)
        for ax in axes[len(dates) :]:
            ax.set_visible(False)
        fig.suptitle(
            ko_title if ko else "Parking exits on held-out shows",
            fontsize=16,
        )
        fig.supxlabel(
            "예정 종료 후 경과 시간 (분)" if ko else "Minutes after scheduled end"
        )
        fig.supylabel("5분당 출차 대수" if ko else "Vehicles per 5 minutes")
        fig.legend(
            *axes[0].get_legend_handles_labels(),
            loc="upper center",
            bbox_to_anchor=(0.5, 0.955),
            ncol=4,
            frameon=False,
        )
        fig.tight_layout(rect=(0.015, 0.025, 1, 0.92))
        fig.savefig(path, dpi=155)
        plt.close(fig)


def report(out, summary, catalog, curves, forward, methods):
    (
        raw,
        bg,
        similar,
        hybrid,
        hybrid_park,
        projected,
        overlap,
        projected_overlap,
        advance,
        weather,
    ) = methods
    dates = Counter(r["당일자료상태"] for r in catalog)
    lines = [
        "# KSPO DOME 공연일의 입·출차와 미학습 투어 예측",
        "",
        f"2025년 공연 달력 {len(catalog)}일을 00:00부터 24:00까지 5분씩 집계했다. "
        f"자료 수록 {dates['수록']}일, 부분 {dates['부분']}일, 미확인 {dates['미확인']}일이다. "
        "공연일은 KOPIS와 공원 공지 중 어느 한쪽에라도 KSPO DOME 일정이 있는 날짜다. "
        "회차·시작 시각이 충돌하는 날도 달력에는 남기고 검증에서는 제외했다.",
        "",
        "## 예측 성능",
        "",
        "| 검증 | 방법 | 검증일 / 투어 | 첫 피크 MAE(분) | 5분 출차 MAE(대) | 3시간 총출차 MAE(대) |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for r in summary:
        if r["가중"] == "공연일 동일가중":
            lines.append(
                f"| {r['검증']} | {r['방법']} | {r['공연일수']} / {r['투어수']} | "
                f"{r['첫피크절대오차_분']:.1f} | {r['5분출차_MAE_대']:.1f} | {r['3시간총량절대오차_대']:.1f} |"
            )
    test = {
        r["방법"]: r
        for r in summary
        if r["검증"] == forward and r["가중"] == "공연일 동일가중"
    }
    headline = [
        "",
        f"상반기 세 투어만 학습하고 하반기 다른 세 투어의 7일을 비교했다. 유사 곡선에서 피크 주변만 조정하자 5분 평균절대오차가 "
        f"{test[hybrid_park]['5분출차_MAE_대']:.1f}대에서 {test[projected]['5분출차_MAE_대']:.1f}대로 줄었다. "
        f"피크 시각 오차는 {test[projected]['첫피크절대오차_분']:.1f}분, 3시간 총량 오차는 {test[projected]['3시간총량절대오차_대']:.1f}대다.",
        "",
        f"공연 전날에는 당일 입차를 생략한 방법을 사용할 수 있다. 같은 7일에서 5분당 오차는 {test[advance]['5분출차_MAE_대']:.1f}대였다. "
        "여기서 출차는 공원 전체 차량이다. 표의 정확도는 같은 공연일을 반복해서 개선에 사용한 결과이며, 추가 투어의 두 회차는 따로 평가했다.",
    ]
    lines[1:1] = headline
    heldout = [r for r in curves if r["검증"] == forward]
    observed_total = sum(r["관측_대"] for r in heldout)
    outside_shape = sum(r["관측_대"] for r in heldout if r[raw] == 0)
    balanced, analog = test[bg], test[similar]
    lines.extend(
        [
            "",
            f"하반기 검증에서 같은 평시 출차를 더한 두 방법을 비교하면, 유사 공연의 3시간 총량 오차는 "
            f"{balanced['3시간총량절대오차_대']:.1f}대에서 {analog['3시간총량절대오차_대']:.1f}대로 줄었다. "
            f"5분당 오차 차이는 {balanced['5분출차_MAE_대'] - analog['5분출차_MAE_대']:.1f}대에 그쳤다. "
            f"첫 피크 시각은 유사 공연이 {analog['첫피크절대오차_분'] - balanced['첫피크절대오차_분']:.1f}분 더 빗나갔다. "
            "세 투어의 결과로는 피크 시각 예측기를 교체할 근거가 부족하다.",
        ]
    )
    lines.extend(
        [
            "",
            "## +60분 피크와 유사 공연 총량을 결합한 5분 곡선",
            "",
            "각 회차의 예정 종료 후 180분을 36개 구간으로 나눈다. 유사 공연이 예측한 36개 구간 합계를 T로 두고, "
            "각 구간에 T × (그 구간의 기준 대수 / 기준 곡선의 3시간 합계)를 배분한다. 구간 예측은 소수 대수의 기댓값으로 저장했다. "
            "평가 대상 공연의 실제 총량이나 피크는 이 계산에 들어가지 않는다.",
            "",
            "- 단순 결합은 기존 +60분 곡선을 그대로 비례 조정한다. 공연 차량 예측이 0인 구간은 결합 뒤에도 0대다.",
            "- 평시 포함 결합은 기존 +60분의 각 구간에 해당 회차의 평시 출차 36구간 평균을 똑같이 더한 후 비례 조정한다. "
            "일정한 값을 더하므로 +60분 원곡선의 공동 피크 범위가 유지된다. 이 방식은 시간대별 평시 출차를 더하는 기존 비교모형과 구별된다.",
            "",
            "두 결합 방식 모두 첫 피크와 공동 피크 시각은 기존 +60분 예측에서, 3시간 총량은 같은 검증 분할의 유사 공연 예측에서 가져온다. "
            "아래는 결합 방식에서 비교 대상의 평균 절대오차를 뺀 값이다. 음수이면 결합 방식의 오차가 작다.",
            "",
            "| 하반기 검증 | 비교 대상 | 첫 피크 차이(분) | 5분당 차이(대) | 총량 차이(대) |",
            "|---|---|---:|---:|---:|",
            *[
                f"| {name} | {base} | "
                + " | ".join(
                    f"{test[name][key] - test[base][key]:+.1f}"
                    for key in (
                        "첫피크절대오차_분",
                        "5분출차_MAE_대",
                        "3시간총량절대오차_대",
                    )
                )
                + " |"
                for name in (hybrid, hybrid_park)
                for base in (raw, bg, similar)
            ],
            "",
            f"하반기 실제 출차 {observed_total:,}대 중 {outside_shape:,}대({outside_shape / observed_total:.1%})가 기존 +60분 예측이 0대인 구간에 있었다. "
            f"단순 결합은 나머지 구간에 3시간 예측량을 모두 배분한다. 평시 평균을 포함하면 5분당 오차는 "
            f"{test[hybrid]['5분출차_MAE_대']:.1f}대에서 {test[hybrid_park]['5분출차_MAE_대']:.1f}대로 줄었다. "
            f"같은 날 유사 공연 단독의 5분당 오차는 {analog['5분출차_MAE_대']:.1f}대였다.",
            "",
            "이 결합식은 앞선 결과를 보고 정했다. 같은 투어의 회차를 이웃에서 제외했지만, 하반기 7일은 방법을 정한 뒤 처음 보는 평가 표본은 아니다.",
            "",
            "![같은 하반기 7일의 결합 예측과 관측](하반기_결합_출차곡선.png)",
            "",
            "![하반기 7일의 관측과 예측](하반기_공연일별_출차곡선.png)",
            "",
            "## 자료와 검증 방법",
            "",
            "- 월별 원본은 입차 기준월과 검증된 중복 파티션을 이용해 3,091,265건을 선택했다. 월별 입차 기록이 없는 날은 API 008을 확인했다. "
            "두 자료를 더하지 않고 하루에 한 원본을 사용했다. 출차는 실제 출차일·출차 시각에 집계하고 잔여 주차 대수 차분은 사용하지 않았다. "
            "각 출처의 일별 입·출차 합과 원본 대조 때 별도로 만든 분별 출차 합계가 모두 일치했다.",
            "- 수록은 해당 원본의 입차 기준일 수록을 뜻한다. 장기주차나 이전 입차일 누락의 영향이 남을 수 있다. "
            "부분 기록(8월 2일 포함)은 확인된 건수만, 미확인 구간은 빈칸으로 남겼다. "
            "5분 표는 달력 날짜당 288행이다. 평가용 36개 구간은 예정 종료부터 자정을 넘어가도 이어진다. 모든 시각은 KST이고 끝 경계는 제외한다.",
            "- 팀의 대형·단독 분류, 하루 한 회차, 공원 공지와 KOPIS의 시작 시각 일치, 예정 종료 확보, 수록된 입차·출차 관측 창을 요구했다. "
            "주변 소규모 행사는 팀 단독 분류와 함께 존재할 수 있다. 13일의 서로 다른 KOPIS ID 6개는 서로 다른 투어·공연명이다. "
            "각 투어의 모든 회차를 묶었다. 출차 피크가 뚜렷한지 여부로 평가일을 고르지 않았다.",
            "- 주 비교는 상반기 6일·3개 투어만 이웃 후보로 고정하고 하반기 7일·다른 3개 투어를 검증했다. "
            "추가 비교는 6개 투어를 하나씩 통째로 제외했다. 이 추가 비교에는 평가일 이후의 다른 투어도 이웃 후보로 들어간다.",
            "- 평시는 팀의 비공연일 중 KSPO DOME·공원 행사 달력과 겹치지 않는 과거 날짜로 계산했다. 같은 요일이 3일 미만이면 "
            "같은 평일·주말 구분, 여기에도 3일 미만이면 요일을 섞어 최근 최대 8일을 사용했다. 주말 비공연일 부족으로 "
            "주말 배경에도 평일 교통이 들어간다. 일자 목록에 실제 참조 날짜를 기록했다.",
            "- 유사도는 예정 종료 차이(60분당 1점), 평일·주말 차이(1점), 전날까지 공지된 주변 행사 수 차이(1건당 1점), "
            "공연 첫 시작 전 2시간의 입차 대수와 평시 입차 대수의 비율 차이(각각 1대 더한 배율, 두 배당 1점)를 합산했다. "
            "각 투어에서 가장 가까운 회차 하나씩, 최대 세 투어를 선택한다. 상반기 학습에서는 투어가 세 개뿐이라 세 투어가 모두 들어간다. "
            "그 회차들의 5분별 (관측 출차−각 회차 평시 출차)를 예정 종료에 맞춰 평균하고 대상일 평시 출차를 더했다. 음수 예측은 0으로 제한했다. "
            "대상일의 종료 후 관측은 채점에만 썼다. 과거 입차 원표가 공연 시작 시점까지 실시간으로 제공됐다고 확인한 것은 아니며, 운영 재현에는 당시 유입 관측이 필요하다.",
            "- 기존 +60분은 웹 엔진 R1120 균등 출발에 팀 표의 최대 관람객 수를 넣은 기존 계산을 그대로 재현했다. 이 관객 수는 사후 확보한 대리 입력이다. "
            "고정 곡선은 공연 관객 차량 규모이고 관측은 공원 전체 출차다. 같은 평시를 더한 기준선도 함께 비교했다. "
            "+60분은 앞선 상반기 분석에서 정했고 차량 비율·처리량에는 2025년 자료가 쓰였으므로, 기존 모형의 모든 계수가 독립 검증된 결과로 해석하기는 어렵다.",
            "- 첫 피크는 5분 대수가 공동 최대인 구간 중 가장 이른 시작 시각이다. 회차별 오차표에는 전체 공동 피크 범위와 가장 가까운 5분 구간의 시차도 담았다. "
            "5분 MAE는 36개 구간에서 대수 차이의 절댓값을 평균한다. 3시간 총량 MAE는 36개 구간을 먼저 합친 뒤 회차별 절대오차를 평균한다. "
            "표는 공연일을 동일 가중했고 CSV에 투어 동일 가중 결과도 있다.",
            "",
            "## 파일과 재현",
            "",
            "- [공연일별 5분 입·출차](공연일별_5분_입출차.csv) · [일정·자료범위·참조일·제외 사유](공연일_목록과_자료범위.csv)",
            "- [모델별 점수](모델별_오차.csv) · [회차별 점수와 이웃 투어](공연일별_오차.csv) · [5분별 관측과 예측](5분별_예측과_관측.csv)",
            "",
            "저장소 루트에서 Python(numpy, pandas, matplotlib)과 Node.js로 실행한다. 작업공간에는 기존 감사 자료, API CSV.gz, 공원 일정이 있어야 한다.",
            "",
            "```sh",
            "python validation/compare_parking_curves.py --workspace <기존-분석-작업공간> --monthly-dir <월별-CSV-폴더>",
            "```",
            "",
        ]
    )
    extra = [r for r in curves if r["검증"] not in (forward, "투어 하나씩 제외")]
    lines += [
        "## 유사 곡선에서 피크 주변만 조정한 결과",
        "",
        "유사 공연으로 계산한 5분 대수를 출발점으로 삼아 +60분 예측의 공동 피크 구간을 같은 높이로 맞췄다. "
        "이 높이를 넘는 구간에서만 차량을 옮겨 제곱 차이를 최소화했다. 피크 밖은 최대보다 최소 1대 낮게 제한했다(미소 총량에서는 축소). 회차별 오차표에 예측 최대의 95% 이상인 모든 시간 구간도 담았다. 3시간 총량은 그대로 보존한다.",
        "",
        "주변 공연은 전날까지 등록된 공지로 회차별 예정 종료를 복원했다. DOME 예정 종료 전후 60분 안에 한 회차 이상 끝나는 행사 수를 이웃 선택에 사용했다. "
        "어느 한쪽에라도 해석하지 못한 공지가 있으면 그 쌍은 전날 공지된 전체 행사 수로 비교한다. 표의 ‘종료 중첩’ 두 방법만 이 규칙을 쓴다.",
        "",
        f"하반기 7일에서 5분당 MAE는 평시 평균을 섞은 기존 결합 {test[hybrid_park]['5분출차_MAE_대']:.2f}대, "
        f"피크 주변 최소 조정 {test[projected]['5분출차_MAE_대']:.2f}대, 종료 중첩까지 적용하면 {test[projected_overlap]['5분출차_MAE_대']:.2f}대다.",
        "",
        f"공연 전날에도 쓸 수 있도록 당일 입차를 전혀 쓰지 않는 조건도 비교했다. 전날 공지된 전체 행사 수와 예정 종료, 평일·주말 구분으로 이웃을 정하고 같은 피크 조정을 적용했다. "
        f"하반기 7일의 5분당 오차는 {test[advance]['5분출차_MAE_대']:.2f}대, 3시간 총량 오차는 {test[advance]['3시간총량절대오차_대']:.1f}대다. 관객 수는 기존과 같은 대리 입력이다.",
        "",
        f"기온 실험은 시작 직전 정시의 기온을 확보한 쌍에만 유사도 거리 10℃당 1점을 더했다. 하반기 7일의 5분당 오차는 {test[weather]['5분출차_MAE_대']:.2f}대다. "
        "연계 파일의 자료수집일은 공연 다음 해이고 당시에 발표된 예보가 없어 사전 운영식에서 기온을 제외했다. [사용한 기온과 자료수집일](공연전_기온근거.csv)",
        "",
        "추가 검증은 날짜·요일별 공원 공지와 양쪽 자료의 러닝타임이 일치하는 회차만 복원했다. "
        "기존 하반기 7일 및 투어 교차검증과 따로 채점하며, 추가 회차는 모든 방법의 학습에서 제외했다. 학습 후보는 기존 상반기 세 투어로 고정했다. "
        f"추가 평가일은 {len({r['공연일'] for r in extra})}일이다. 표의 ‘날짜별 공지로 복원한 추가 투어’ 행을 참조한다.",
        "",
        "![피크 주변 조정과 실제 5분 출차](피크조정_출차곡선.png)",
        "",
        "[주변 행사별 공지·회차 종료·중첩 판정](주변공연_종료중첩.csv) · [추가 회차 일정 근거](추가검증_회차근거.csv)",
        "",
    ]
    (out / "검증보고서.md").write_text("\n".join(lines), encoding="utf-8")
    observed_style = (
        "관측_대",
        "실제 공원 출차",
        "Observed park exits",
        "#162337",
        "-",
        2.2,
    )
    similar_style = (
        similar,
        "유사 공연과 평시",
        "Similar shows + background",
        "#007a78",
        "-",
        1.8,
    )
    plot(
        out / "피크조정_출차곡선.png",
        heldout + extra,
        [
            observed_style,
            similar_style,
            (
                projected,
                "피크 주변 최소 조정",
                "Peak-constrained analog",
                "#cb6438",
                "--",
                1.8,
            ),
        ],
        "공원 전체 5분별 출차 · 하반기와 추가 미학습 투어",
    )
    plot(
        out / "하반기_공연일별_출차곡선.png",
        heldout,
        [
            observed_style,
            (raw, "기존 +60분", "Fixed +60 min", "#ac7c3b", "--", 1.5),
            (bg, "기존 +60분과 평시", "Fixed +60 + background", "#a38ba5", ":", 1.6),
            similar_style,
        ],
        "미학습 공연일의 5분별 출차 예측",
    )
    plot(
        out / "하반기_결합_출차곡선.png",
        heldout,
        [
            observed_style,
            (similar, "유사 공연", "Similar shows", "#007a78", ":", 1.6),
            (hybrid, "단순 비례 결합", "Proportional hybrid", "#b06b24", "--", 1.6),
            (
                hybrid_park,
                "평시 포함 결합",
                "Hybrid with background",
                "#7456a7",
                "-",
                1.9,
            ),
        ],
        "미학습 공연일의 출차 곡선 · +60분 피크와 유사 공연 총량",
    )
