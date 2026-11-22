# KSPO DOME 공연 퇴장 안전 시뮬레이터

한국체육산업개발(주) 공공데이터 활용 경진대회 출품작 (제출 마감 2026-12-01 18:00)

공연이 끝난 뒤 관객이 어느 출구로 언제 빠져나가는지 계산해, 병목이 생기는 문과 분산 퇴장안을 미리 보여 주는 **기관 안전관리자용 계획 도구**입니다. 계산 결과는 공연일에 직접 수집한 실측 데이터로 보정·검증합니다.

## 폴더 구조

| 폴더 | 내용 | 담당 |
| --- | --- | --- |
| `collector/` | 서울시 실시간 도시데이터(올림픽공원) 5분 간격 수집기 | 개발 |
| `model/` | 퇴장 경로 네트워크·유량 계산 모델 | 개발 · PM |
| `web/` | 시뮬레이션 웹 화면 | 개발 · 디자인 |
| `data/raw/` | 원본 데이터 (수집 CSV, 내려받은 공공데이터) | 전체 |
| `data/processed/` | 가공 데이터 (`seats.csv`, `exits.csv`, 기준값 표, 출차 곡선 등) | 데이터 |
| `docs/` | 설계서, 검증 보고서, 그림 | PM · 데이터 · 디자인 |
| `.github/workflows/` | 공연일 자동 수집(GitHub Actions) | 개발 |

## 실시간 인구 수집기

서울시 실시간 도시데이터의 올림픽공원 인구를 2분 간격으로 받아 `data/raw/population/`에 쌓습니다.

- **자동 실행**: `.github/workflows/collect-population.yml`이 공연일(11/20~22, 11/27~29)에 맞춰 실행되고, `collector/schedule.json`의 시간대(공연 시작 ~ 시작 후 300분. 데이터가 약 30분 늦게 반영되므로 실제로는 시작 30분 전 ~ 시작 후 약 270분 상황) 동안 수집합니다. 20분마다 수집 파일을 저장소에 커밋합니다.
- **시험 실행**: 저장소 Actions → "실시간 인구 수집" → Run workflow → 시험 수집 시간(분) 입력
- **파일**: `라벨.csv`(분석용 표) + `라벨.jsonl`(원본 응답). 같은 `ppltn_time`이 여러 번 찍힐 수 있으니 분석할 때 중복을 제거하세요.
- **시험 코드**: `python3 -m unittest collector/test_collect.py`

## 퇴장 계산 모델 (v1)

설계서: 노션 "퇴장 계산 모델 설계서 v1". 공연장을 점과 선으로 나타내고 5초마다 선별 통과 가능 인원만큼 내보내며 대기열을 계산합니다. 거의 같은 길이(5m 이내)인 길이 여럿이면 통과 가능 인원에 비례해 나눠 갑니다.

출구·복도 번호 기준: `docs/KSPO_DOME_2F_exit_numbers.png` (외부 문 E-1~E-9 = 방풍실 #1~#9, 게이트 2-1·2-2·2-3문에 3개씩 / 2층 복도 C-2-01~12, 북쪽부터 시계 방향)

```bash
python3 -m model.make_real                       # 실제 좌석 입력 만들기 (data/raw/seats_exits_v1 → data/processed/real/)
python3 -m model.egress --data data/processed/real --scenario S0   # 실제 좌석 기준 계산
python3 -m model.egress --data data/processed/real --scenario W180 # 문 폭 1.8m 민감도
python3 model/make_sample.py                     # 임시 입력 파일 만들기 (data/processed/sample/)
python3 -m model.egress --scenario S0            # 기본 시나리오 계산 → results/S0/
python3 -m model.egress --scenario S1            # 게이트 1곳 폐쇄 (2-1문, 서쪽)
python3 -m model.egress --scenario S2            # 구역별 시차 퇴장 (2층 먼저, 3층 5분 뒤)
python3 -m model.egress --scenario S3            # 무대·관객 변화 (로이킴 배치, 약 8,000명)
python3 -m unittest model/test_egress.py -v      # 손계산 시험 T1~T4
```

- **입력** (`--data` 폴더): `seats.csv`(구역ID, 층, 좌석수, 플로어여부, 판매여부), `links.csv`(출발점, 도착점, 길이_m, 폭_m, 종류, 메모), `params.json`(기준값·시나리오). `exits.csv`는 참고용.
- **결과**: `summary.json`(전원·90% 퇴장 시간, 병목 상위 5, 외부 문별 인원, 사용한 기준값), `timeline.csv`(1분마다 선별 통과·대기 인원)
- 시나리오 키: `제외_구역`(S16 같은 좌석 구역 목록, 해당 구역 0명), `관객_수`(남은 좌석에 비례 배분), `닫는_문`(목록), `구역_출발_지연_분`(구역ID 앞부분 → 분), `동시_출발`, `premove_min`, `문_폭_m`(종류가 '문'인 선의 폭을 바꿈, 민감도용)
- `data/processed/sample/`: **모두 임시값** (구조 확인용)
- `data/processed/real/`: **실제 좌석 수 14,151석**(플로어 제외)과 도면 위치. 원본은 `data/raw/seats_exits_v1/`(이승원, 11/18)이며 고치지 않습니다. 모델ID↔원본ID는 `id_map.csv`.
  - 구역 → 출입구·계단 배정은 이승원 판독표(`data/raw/data_inputs_v2/zone_exit_links.csv`, 좌석배치도 각도 기준 추정)를 씁니다.
  - 아직 **가정값**: 외부 문 폭 2.35m(실명표 '2,350'이 문 폭인지 미확인), 출입구·계단 폭 2.4m, 복도 길이·폭, 장애인석·BOX 배정. 자세한 내용은 `model/make_real.py` 맨 위.
  - 대표 시나리오 전원 퇴장(문 폭 2.35 / 2.0 / 1.8m): S0 14.7 / 17.2 / 19.2분, S1 16.8 / 19.4 / 21.8분, S2(3층 5분 뒤) 17.8 / 18.6 / 20.2분, S3(로이킴 배치) 11.8 / 11.8 / 11.8분
  - 공연별 실제 배치(이승원, `data/raw/show_layout_v1/`): 두 공연 모두 엔드 무대라 무대 뒤 S16~S23·S44~S52 미판매, 로이킴은 S24·S43도 제외. 시나리오 `R1120`(로이킴 약 8,000명), `C1127`(조용필 10,000명 임시). 이때 문 앞 대기는 거의 없고(최대 3~4초) 전원 퇴장 약 12분은 대부분 출발 퍼짐(0~10분 가정)에서 옴 → 실측 보정의 핵심은 출발 시간
  - 기준값 근거: `data/raw/data_inputs_v2/reference_values.csv`(SFPE·IMO·Green Guide·도시철도 설계 지침 대조), `data/raw/movement_v1/`(느림·기준·빠름 근거표)
  - 문 통과량: 기준 1.3(SFPE·IMO 최대), 느림 0.92(경기장 관찰 평균) → 시나리오 `Q092`, 웹 입력 "문 통과량". S0 기준 14.7분 → 느림 19.8분

## 웹 화면 (뼈대)

`web/`은 서버 없이 도는 정적 웹사이트입니다. 계산 모델을 브라우저용(`web/egress.js`)으로 옮겨서, 조건을 바꾸면 그 자리에서 다시 계산합니다.

```bash
cd web && python3 -m http.server 8000     # 브라우저에서 http://localhost:8000
node web/egress.test.mjs                  # 브라우저 계산이 파이썬 계산과 같은지 확인
python3 web/py_reference.py               # (모델을 고쳤으면) 비교 기준 다시 만들기
```

- 화면: ① 공연 조건 ② 병목 결과 ③ 시나리오 비교(대표 3개 × 문 폭 2.35·2.0·1.8m) ④ 공연장 밖(역·주차장 도착 시간대, `web/data/outside.json` 가정값) ⑤ 보고서(인쇄/PDF)
- 데이터: `web/data/index.json`에 데이터 묶음을 등록하고 `web/data/<id>/`에 `seats.csv`·`links.csv`·`params.json`·`layout.json`을 둡니다. 지금은 `real`(기본)과 `sample`.
- 디자인: `web/style.css`는 기능 확인용 기본 스타일입니다. 디자이너 시안이 오면 바꿉니다.
- 배포: 저장소를 공개로 바꾼 뒤 `.github/workflows/deploy-web.yml`을 실행하면 GitHub Pages로 올라갑니다.

## 실측 검증 (실시간 인구 ↔ 계산)

공연일에 모은 올림픽공원 실시간 인구가 줄어드는 곡선과 계산한 퇴장 곡선을 겹쳐 봅니다.

```bash
python3 validation/compare_population.py --show 1120_로이킴      # → results/validation/1120_로이킴/ (summary.json, compare.csv, compare.png)
python3 -m unittest validation/test_compare.py -v              # 가짜 실측으로 비교 코드 시험
```

- 공연 종료 시각은 `validation/shows.json`에 근거와 함께 적습니다. 비어 있으면 인구가 줄기 시작한 시각으로 추정합니다(실제보다 5~10분 늦을 수 있음).
- 실시간 인구는 공원 전체 단위라 외부 문을 나와 공원 밖까지 걷는 시간(`--walk-min`, 기본 5분, 가정)만큼 계산 곡선을 늦춰 비교합니다.
- 비교하는 것: 빠진 인원(실측 ÷ 관객 수), 50%·90%가 빠진 시각, 두 곡선의 평균 차이. 문별 결과는 이 데이터로 검증할 수 없습니다.

## 공연일 출차 분석 (입출차 원본 ↔ 공연장 밖)

```bash
python3 validation/parking_surges.py <출차_분단위_출차문별_2025_01-11.csv>   # → results/validation/parking/
```

- 입력은 월별 입출차 원본 12개를 날짜 기준으로 합쳐 2025년 1~11월 고유 행만 분 단위·출차문별로 센 파일입니다(용량이 커서 저장소에는 넣지 않음, 팀 드라이브·PM 컴퓨터 보관).
- 2025년 대형 공연일 97일 중 71일에서 공연 후 출차 급증의 시작부터 끝까지 찾았습니다(결과: `data/processed/parking/`). 정의석 분석(76일, 12월 API 포함)과 겹치는 날의 급증 시작 시각은 중앙값 차이 0분으로 일치합니다.
  - 초과 출차 중앙값 1,028대, 차량당 2.5명이면 관람객의 약 18% → 공연장 밖 탭 차량 비율
  - 10분 최대 출차 중앙값 262대 → 주차장 출구 처리량 26대/분 (출구에서 줄이 생김)
  - 급증 시작 후 50%는 35분, 90%는 55분에 빠짐. 계산(S0)은 첫 출차 후 약 25분·45분으로 실측보다 10~15분 빠름

## 활용 데이터

**한국체육산업개발(주) 개방 데이터**
- 올림픽공원 공연장 실감형 콘텐츠 (KSPO DOME 3D 모델) — 공공데이터포털 15127487
- 올림픽공원 2025 차량입출차·공연·날씨 연계 데이터 — 문화공공데이터광장
- 올림픽공원 입출차정보(전체구역) 2025 — 공공데이터포털 15159093
- KSPO DOME 평면도·좌석배치도 — 한국체육산업개발 누리집

**타기관 데이터**
- 서울시 실시간 도시데이터 (올림픽공원, POI127)
- 서울교통공사 역별 일별 시간대별 승하차인원

## 규칙

- **API 키·비밀번호는 코드나 파일에 절대 넣지 않습니다.** 저장소 Settings → Secrets and variables → Actions에 `SEOUL_API_KEY`로 등록해서 씁니다.
- 파일 이름: `날짜_파트_내용` (예: `1120_수집_실시간인구.csv`)
- 큰 원본 파일(수십 MB 이상)은 저장소 대신 공유 드라이브에 두고 링크만 `docs/`에 남깁니다.
