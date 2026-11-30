// 2026 한국체육산업개발 공공데이터 활용 경진대회 기획서(기획 요약서 + 상세 기획서) 초안
const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, ImageRun,
  AlignmentType, WidthType, ShadingType, BorderStyle, LevelFormat, PageBreak,
  HeadingLevel, Footer, PageNumber, VerticalAlign, HighlightColor,
} = require("docx");

const IMG = __dirname + "/img/";
const SIZES = JSON.parse(fs.readFileSync(__dirname + "/sizes.json"));
SIZES["input_c.png"] = [2880, 1270];
const FONT = "맑은 고딕";
const NAVY = "1B2433", PRIMARY = "4A6285", LINE = "C9D0DA", SOFT = "EEF1F5";
const W = 9746; // A4 본문 폭(DXA, 좌우 여백 0.75in)

// ---------- 작은 도우미 ----------
const t = (text, o = {}) => new TextRun({ text, font: FONT, ...o });
const todo = (text) => new TextRun({ text, font: FONT, highlight: HighlightColor.YELLOW });
const p = (runs, o = {}) => new Paragraph({ children: (Array.isArray(runs) ? runs : [runs]).map((r) => (typeof r === "string" ? t(r) : r)), spacing: { after: 100, line: 300 }, ...o });
const h1 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_1, children: [t(text)] });
const h2 = (text) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [t(text)] });
const guide = (text) => new Paragraph({ children: [t(text, { color: "7A8494", size: 18, italics: true })], spacing: { after: 80 } });
const bullet = (runs, level = 0) => new Paragraph({ numbering: { reference: "dot", level }, children: (Array.isArray(runs) ? runs : [runs]).map((r) => (typeof r === "string" ? t(r) : r)), spacing: { after: 60, line: 290 } });
const num = (runs) => new Paragraph({ numbering: { reference: "num", level: 0 }, children: (Array.isArray(runs) ? runs : [runs]).map((r) => (typeof r === "string" ? t(r) : r)), spacing: { after: 60, line: 290 } });
const brk = () => new Paragraph({ children: [new PageBreak()] });

function img(file, widthPx, caption) {
  const [w, h] = SIZES[file];
  const out = [new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 80, after: 40 }, keepNext: true,
    children: [new ImageRun({ type: "png", data: fs.readFileSync(IMG + file), transformation: { width: widthPx, height: Math.round((h * widthPx) / w) } })] })];
  if (caption) out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 160 }, children: [t(caption, { size: 18, color: "5B6676" })] }));
  return out;
}
const border = { style: BorderStyle.SINGLE, size: 4, color: LINE };
const borders = { top: border, bottom: border, left: border, right: border };
function cell(content, width, o = {}) {
  const paras = (Array.isArray(content) ? content : [content]).map((c) =>
    c instanceof Paragraph ? c : new Paragraph({ alignment: o.align ?? AlignmentType.LEFT, spacing: { after: 0, line: 270 },
      children: (Array.isArray(c) ? c : [c]).map((r) => (typeof r === "string" ? t(r, { size: o.size ?? 19, bold: o.bold, color: o.color }) : r)) }));
  return new TableCell({ children: paras, width: { size: width, type: WidthType.DXA }, borders, verticalAlign: o.valign ?? VerticalAlign.CENTER,
    shading: o.fill ? { fill: o.fill, type: ShadingType.CLEAR, color: "auto" } : undefined,
    margins: { top: 70, bottom: 70, left: 110, right: 110 }, columnSpan: o.span });
}
// rows: 첫 행은 머리글
function table(widths, rows, o = {}) {
  return new Table({ width: { size: widths.reduce((a, b) => a + b, 0), type: WidthType.DXA }, columnWidths: widths,
    rows: rows.map((r, i) => new TableRow({ tableHeader: i === 0 && !o.noHead,
      children: r.map((c, j) => cell(c, widths[j], i === 0 && !o.noHead ? { fill: SOFT, bold: true, size: 18, color: NAVY } : (o.firstCol && j === 0 ? { fill: "F7F8FA", bold: true } : {}))) })) });
}
const gap = () => new Paragraph({ spacing: { after: 120 }, children: [] });

// ---------- 기획 요약서 (1장) ----------
const L = 2300, R = W - L;
const summary = [
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [t("기획 요약서", { size: 34, bold: true, color: NAVY })] }),
  new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [L, R], rows: [
    new TableRow({ children: [cell("1. 활용사례명", L, { fill: SOFT, bold: true }), cell([[t("KSPO DOME 공연 퇴장 안전 시뮬레이터", { bold: true, size: 21 })], "공연이 끝난 뒤 관객이 어느 문으로 언제 빠져나가는지 계산해, 막히는 문과 분산 퇴장안을 공연 전에 보여 주는 안전관리자용 웹 도구"], R)] }),
    new TableRow({ children: [cell("2. 사용한 공공데이터명", L, { fill: SOFT, bold: true }), cell([
      [t("한국체육산업개발(기관) ", { bold: true }), t("올림픽공원 공연장 실감형 콘텐츠(KSPO DOME 3D 모델), 올림픽공원 2025 차량입출차·공연·날씨 연계 데이터, 올림픽공원 입출차정보(전체구역) API, 올림픽공원 입출차 월별 데이터, KSPO DOME 평면도·좌석배치도")],
      [t("타 기관 ", { bold: true }), t("서울시 실시간 도시데이터(올림픽공원), 서울교통공사 역별 시간대별 승하차 인원·엘리베이터 설치현황, 서울시 호선별 역별 승하차 인원")],
    ], R)] }),
    new TableRow({ children: [cell("3. 요약", L, { fill: SOFT, bold: true }), cell([
      "대형 공연이 끝나면 1만 4천여 명이 15분 안팎에 한꺼번에 빠져나갑니다. 지금은 어느 문이 언제 막히는지 공연 전에 숫자로 확인할 방법이 없습니다.",
      "이 도구는 기관이 공개한 3D 모델과 평면도로 객석 52개 구역에서 외부 문 9곳까지의 퇴장 경로망을 만들고, 문 폭과 통과 속도로 문별 대기 줄과 전원 퇴장 시간을 계산합니다. 결과는 평면도와 기관 3D 모델 위에 시간대별로 재생합니다.",
      "안전관리자는 판매 구역·닫는 문·층별 퇴장 시차를 바꿔 시나리오를 비교하고, 모두가 따라도 쏠리지 않는 구역별 출구 배정과 안내 인력 배치표·A4 보고서를 바로 얻습니다. 관객은 좌석 구역만 고르면 배정 출구와 예상 대기를 휴대폰으로 봅니다. 계산은 공연일 실시간 인구와 2025년 출차 기록 309만 건으로 실제 퇴장과 맞춰 보았습니다.",
    ], R)] }),
    new TableRow({ children: [cell("4. 기대효과", L, { fill: SOFT, bold: true }), cell([
      [t("안전 계획의 근거: ", { bold: true }), t("공연마다 막히는 문·시간대·필요 인력을 숫자로 제시해 재해대처계획(매년 12월 31일 신고)과 현장 인력 배치에 바로 사용")],
      [t("관객 안전: ", { bold: true }), t("7개 구역의 출구만 바꿔 안내해도 가장 긴 줄 456명 → 191명(스탠드 만석 기준), 가장 긴 대기 1분 35초 → 31초(전원 퇴장은 오히려 0.4분 단축)")],
      [t("기관 데이터 활용: ", { bold: true }), t("3D 모델·입출차 데이터를 관객 안내가 아닌 기관의 안전 업무에 연결한 첫 사례")],
      [t("지역 혼잡 완화: ", { bold: true }), t("공연장 밖 지하철역·주차장 도착 시간대를 함께 계산해 주변 혼잡 분산")],
    ], R)] }),
  ] }),
  new Paragraph({ spacing: { before: 200, after: 80 }, children: [t("한눈에 보기", { bold: true, size: 22, color: NAVY })] }),
  (() => {
    const NB = { top: { style: BorderStyle.NONE }, bottom: { style: BorderStyle.NONE }, left: { style: BorderStyle.NONE }, right: { style: BorderStyle.NONE } };
    const LW = 5200, RW = W - LW;
    const [dw, dh] = SIZES["dome_crop.png"];
    const kpi = (big, unit, label) => [
      new Paragraph({ spacing: { before: 60, after: 0 }, children: [t(big, { size: 40, bold: true, color: NAVY }), t(" " + unit, { size: 20, color: NAVY })] }),
      new Paragraph({ spacing: { after: 120 }, border: { bottom: { style: BorderStyle.SINGLE, size: 4, color: LINE, space: 6 } }, children: [t(label, { size: 18, color: "5B6676" })] }),
    ];
    return new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [LW, RW], rows: [new TableRow({ children: [
      new TableCell({ width: { size: LW, type: WidthType.DXA }, borders: NB, verticalAlign: VerticalAlign.CENTER, children: [
        new Paragraph({ children: [new ImageRun({ type: "png", data: fs.readFileSync(IMG + "dome_crop.png"), transformation: { width: 330, height: Math.round(dh * 330 / dw) } })] }),
        new Paragraph({ children: [t("기관 3D 모델 위 퇴장 재생(기둥 높이 = 줄 선 인원)", { size: 16, color: "5B6676" })] }) ] }),
      new TableCell({ width: { size: RW, type: WidthType.DXA }, borders: NB, margins: { left: 240 }, verticalAlign: VerticalAlign.CENTER, children: [
        ...kpi("14,151", "명", "스탠드 좌석이 모두 찼을 때 관객 수 (52개 구역, 플로어 제외)"),
        ...kpi("14.7", "분", "관객이 한꺼번에 나설 때 모두 빠져나가는 시간 (기본 운영)"),
        ...kpi("456 → 191", "명", "7개 구역 출구 배정 시 가장 긴 줄 (스탠드 만석)"),
        ...kpi("20.3 → 2.9", "분", "로이킴 공연 실측 보정 후 오차"),
      ] }),
    ] })] });
  })(),
];

// ---------- 상세 기획서 ----------
const detail = [];
const add = (...xs) => xs.flat().forEach((x) => detail.push(x));

add(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [t("상세 기획서", { size: 34, bold: true, color: NAVY })] }));

// 1. 개요
add(h1("1. 활용사례 개요"));
add(h2("1-1. 활용사례 명"));
add(p([t("KSPO DOME 공연 퇴장 안전 시뮬레이터", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(p("공연이 끝난 뒤 관객이 어느 문으로 언제 빠져나가는지 계산해, 막히는 문과 분산 퇴장안을 공연 전에 보여 주는 기관 안전관리자용 계획 도구입니다."));

add(h2("1-2. 활용사례 기능, 특징 등 세부내용"));
add(img("diagram.png", 640, "그림 1. 서비스 구조: 기관 공공데이터 → 퇴장 계산 → 안전관리 담당자용 결과, 공연 후 실측으로 보정"));
add(p("안전관리 담당자는 네 단계로 씁니다. 공연 조건을 넣고, 막히는 문을 확인하고, 분산 퇴장안을 비교한 뒤, 결과를 보고서로 내보냅니다."));
add(table([1700, 4246, 3800], [
  ["화면", "하는 일", "답하는 질문"],
  ["① 공연 조건", "판매 구역(52개 구역, 공연 배치 불러오기), 닫는 외부 문(평면도에서 클릭), 2층·3층 퇴장 시차, 실제 관객 수 입력", "이번 공연은 어떤 조건인가?"],
  ["② 병목 결과", "문별 통과 인원·대기 줄·대기 시간을 평면도와 기관 3D 모델 위에 시간대별로 재생. 안내 인력을 둘 곳과 시간대, 관객 안내 문구 자동 작성. 역·주차장 도착 시간대", "어느 문이 몇 분 동안 막히는가? 누구를 어디에 세우나?"],
  ["③ 시나리오 비교", "기본 운영·게이트 폐쇄·층별 시차·실제 공연 배치를 나란히 비교. 문 폭·통과 속도를 바꾼 결과 범위. 실제 공연 실측과 계산 비교", "어떤 퇴장 순서가 가장 안전한가? 결과를 얼마나 믿을 수 있나?"],
  ["④ 보고서", "두 상황을 비교한 A4 한 장 보고서(병목 지도·핵심 지표·안내 인력·안내 문구·계산 기준값) PDF 출력", "재해대처계획에 무엇을 근거로 적나?"],
  ["관객 화면", "관객이 좌석 구역을 고르면 기관이 정한 배정 출구, 예상 대기, 역·주차장까지 걷는 시간을 안내(구역별 QR로 바로 열림)", "나는 어느 문으로, 언제 나가면 되나?"],
], { firstCol: true }));
add(gap());
add(img("hero3d_a.png", 620, "그림 2. 병목 결과 화면: 기관 3D 모델 위에서 문별 대기 줄을 기둥 높이로 재생(기본 운영, 스탠드 만석 14,151명)"));
add(img("hero2d_a.png", 620, "그림 3. 같은 결과를 평면도로 재생하는 중간 장면(종료 후 9분 30초, 줄이 가장 긴 무렵)"));
add(p([t("주요 특징", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(bullet([t("기관 3D 모델 위 재생: ", { bold: true }), t("실감형 콘텐츠(KSPO DOME 3D 모델)를 웹용으로 줄여(28MB → 4.9MB) 지붕을 걷어 내고, 외부 문 9곳의 대기 줄을 같은 색 기준으로 보여 줍니다.")]));
add(bullet([t("모두 따라도 맞는 출구 안내: ", { bold: true }), t("한 사람에게 '가장 빠른 문'을 알려 주면 모두 그 문으로 몰려 새 병목이 됩니다. 그래서 구역마다 게이트를 정하고, 전원이 그 배정을 따른다고 두고 다시 계산해 가장 긴 대기를 줄이는 배정을 찾습니다. KSPO DOME은 이미 공연마다 구역별 입장 게이트를 정해 안내하고 있어(예: 로이킴 공연 2-2문 = 1층 1~15·2층 25~42구역), 같은 방식으로 퇴장 게이트를 안내할 수 있습니다.")]));
add(bullet([t("바로 쓰는 결과: ", { bold: true }), t("줄이 50명 이상 생기는 곳과 시간대는 안내 인력 배치표로, 구역별 배정은 관객 안내 문구와 관객 화면으로 바로 나옵니다.")]));
add(bullet([t("가정이 보이는 계산: ", { bold: true }), t("문 폭·통과 속도 같은 기준값과 출처를 화면에 드러내고, 값을 바꿨을 때 결과가 얼마나 달라지는지 범위로 함께 보여 줍니다.")]));
add(bullet([t("설치 없는 웹: ", { bold: true }), t("서버 없이 브라우저에서 계산하는 정적 웹이라 PC·휴대폰 어디서나 열리고 운영비가 들지 않습니다.")]));
add(img("actions.png", 620, "그림 4. 결과에서 바로 나오는 안내 인력 배치(장소·시간대·최대 줄)와 관객 안내 문구"));

add(h2("1-3. 활용사례 서비스 확인 방법"));
add(table([2300, W - 2300], [
  ["구분", "주소·방법"],
  ["웹 서비스", [[t("https://d0nghyeon-kang.github.io/kspo-dome-egress-simulator/")], "PC·휴대폰 브라우저에서 바로 실행(설치·회원가입 없음). 프로젝트 소개 슬라이드(about.html), 관객 화면(my.html) 포함"]],
  ["시연 영상(55초)", [new Paragraph({ spacing: { after: 0 }, children: [new ImageRun({ type: "png", data: fs.readFileSync(IMG + "qr_video.png"), transformation: { width: 64, height: 64 } }), t("  https://d0nghyeon-kang.github.io/kspo-dome-egress-simulator/video/demo.mp4", { size: 19 })] }), "결론 문장 → 평면도 재생 → 안내 인력 → 시나리오 비교 → 관객 화면 → 실측 검증 → 보고서 순서"]],
  ["소스 코드", [[t("https://github.com/D0nghyeon-Kang/kspo-dome-egress-simulator")], "계산 모델(Python·JavaScript), 실시간 인구 수집기, 검증 코드와 데이터"]],
], { firstCol: true }));

// 2. 독창성

add(h1("2. 활용사례의 독창성"));
add(h2("2-1. 활용 공공데이터"));
add(table([600, 3500, 2100, 3546], [
  ["구분", "데이터명", "제공", "이 서비스에서의 쓰임"],
  ["기관", "올림픽공원 공연장 실감형 콘텐츠 (KSPO DOME 3D 모델)", "한국체육산업개발 / 공공데이터포털", "좌석·관중석 출입구 위치 판독, 결과 3D 시각화"],
  ["기관", "올림픽공원 2025 차량입출차·공연·날씨 연계 데이터", "한국체육산업개발 / 문화공공데이터광장", "공연일·관람객 규모, 공연일 시간대별 차량"],
  ["기관", "올림픽공원 입출차정보(전체구역) 2025 API (2,411,225건)", "한국체육산업개발 / 공공데이터포털", "출차 시각 대조, 12월 자료 보완"],
  ["기관", "올림픽공원 입출차 월별 데이터 (2025년 1~11월, 3,091,265건)", "한국체육산업개발 / 문화빅데이터플랫폼", "공연 후 분 단위 출차 곡선, 차량 이용 비율, 주차장 출구 처리량, 검증"],
  ["기관", "KSPO DOME 1·2·3층 평면도, 좌석배치도", "한국체육산업개발 누리집", "외부 문 9곳 위치, 52개 구역 좌석 수(14,151석)"],
  ["타 기관", "서울시 실시간 도시데이터 (올림픽공원)", "서울특별시", "공연일 5분 단위 직접 수집 → 실제 퇴장 곡선"],
  ["타 기관", "역별 일별 시간대별 승하차인원, 엘리베이터 설치현황", "서울교통공사", "공연일 역별 승차 증가 → 역별 이동 비율, 휠체어석 관객에게 역 지상 엘리베이터 출구 안내"],
  ["타 기관", "지하철 호선별 역별 승하차 인원", "서울특별시", "9호선 포함 일별 승차 비교"],
]));
add(guide("※ 보행·문 통과 속도 기준값은 SFPE 핸드북, IMO MSC.1/Circ.1533, 경기장 관찰 연구(Gwynne 외 2009, Gales 외 2020)를 따랐습니다."));

add(h2("2-2. 사례를 활용하게 된 배경 및 활용 우수성"));
add(p([t("배경", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(bullet("이태원 참사 이후 군중 밀집 관리는 공공기관의 핵심 과제가 되었고, 등록 공연장 운영자는 다음 연도 재해대처계획을 매년 12월 31일까지 신고해야 합니다."));
add(bullet("KSPO DOME은 2026년 11월에만 거의 매주말 1만 명 규모 공연이 열리지만, 공연마다 무대 배치와 판매 구역이 달라 어느 문에 사람이 몰릴지도 달라집니다. 안내 인력 배치는 지금 경험에 기대고 있습니다."));
add(bullet("공공데이터포털의 실감형 콘텐츠 설명에도 '사전 시뮬레이션으로 관객 동선 검증'이 활용 예시로 적혀 있지만, 이를 퇴장 안전에 연결한 도구는 없었습니다."));
add(p([t("활용 빈도·비중·가공", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(table([2600, W - 2600], [
  ["원자료", "가공해서 만든 것"],
  ["3D 모델 + 평면도 + 좌석배치도", "객석 52개 구역 → 관중석 출입구 13곳·3층 계단 24곳 → 2층 복도 12구간 → 게이트 3곳 → 외부 문 9곳을 잇는 퇴장 경로망(구역별 근거 표 포함). 3D 모델은 웹용으로 압축해 결과 화면의 배경으로 사용"],
  ["입출차 월별 데이터 309만 건", "대형 공연일 97일 중 71일의 공연 후 출차 급증 구간 추출 → 차량 이용 비율(관람객의 약 18%), 주차장 출구 처리량(분당 약 26대), 출차 곡선(급증 후 50% 35분·90% 55분)"],
  ["실시간 도시데이터", "과거 기록이 남지 않아 공연일마다 5분 간격으로 직접 수집(GitHub Actions 자동 실행) → 공연 후 공원 인구 감소 곡선이라는 팀 고유 실측 자료"],
  ["지하철 승하차", "공연 금요일과 같은 요일 비공연일 비교 → 올림픽공원역 승차 증가가 관람객의 약 61%, 역별 이동 비율로 사용"],
], { firstCol: true }));
add(gap());
add(p([t("다른 서비스와의 차별점", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(table([2100, 2500, 2500, 2646], [
  ["", "관람객용 혼잡·주차 안내", "기관 디지털 트윈(2026.10 시범)", "퇴장 안전 시뮬레이터"],
  ["사용자", "관람객", "안전요원 배치 담당", "공연장 안전관리 담당자"],
  ["핵심 질문", "언제 가면 덜 붐비나", "안전요원이 어디를 못 보나", "공연 후 어느 문이 몇 분 막히나"],
  ["사람 흐름 계산", "없음(과거 통계 표시)", "공개 기능에 없음", "문별 통과 인원·대기·시나리오 비교"],
  ["분산 안내 방식", "덜 붐비는 곳을 추천(모두 따르면 그곳이 붐빔)", "-", "구역별 출구 배정(모두 따른다고 두고 다시 계산)"],
  ["검증", "-", "공개 내용 없음", "실시간 인구·출차·지하철로 실측 비교"],
  ["비용", "-", "유료 SaaS(정부 지원)", "무료 정적 웹"],
], { firstCol: true }));
add(p("디지털 트윈이 '어디를 지킬지'를 보여 준다면, 이 도구는 '사람이 언제 어디로 빠지는지'를 계산합니다. 두 도구를 함께 쓰면 병목 문 앞에 안전요원을 몇 명, 언제 세울지까지 근거를 갖고 정할 수 있습니다.", { spacing: { before: 120, after: 100, line: 300 } }));

// 3. 구체성

add(h1("3. 활용사례의 구체성"));
add(h2("3-1. 계산 방법"));
add(p("공연장을 '구역–출입구–복도–외부 문'을 잇는 연결망으로 나타내고, 각 통로와 문을 지날 수 있는 사람 수(유량)로 계산합니다. 한 명 한 명을 흉내 내는 방식보다 단순해 가정을 설명하고 바꿔 보기 쉽습니다."));
add(num("연결망: 평면도와 3D 모델에서 객석 구역·관중석 출입구·계단·복도·게이트·외부 문을 점으로, 길을 선으로 나타내고 길이와 폭을 넣습니다."));
add(num("출구 배정: 관객은 가장 가까운 게이트로 가고, 거리가 거의 같은 길(5m 이내)은 통과 가능 인원에 비례해 나눠 갑니다. 문을 닫으면 남은 문으로 다시 나눕니다."));
add(num("유량: 문·통로는 폭에 비례한 인원만 통과하고(문·평지 1.3명/초/m, 계단 1.0명/초/m), 더 몰리면 그 앞에 줄이 생깁니다. 5초 단위로 계산합니다."));
add(num("결과: 문별 통과 인원, 줄 길이, 대기 시간, 전원·90% 퇴장 시간, 역·주차장 도착 시간대를 냅니다. 같은 계산을 Python과 브라우저(JavaScript)로 각각 구현해 결과가 같은지 자동 시험합니다."));
add(num("구역별 출구 배정: 구역 하나를 옆 게이트로 옮기고 모든 관객이 배정을 따른다고 두고 다시 계산해, 가장 긴 대기가 가장 많이 줄어드는 한 수를 고르기를 반복합니다(원래보다 80m 넘게 더 걷지 않게, 전원 퇴장이 1분 넘게 늦지 않게). 배정을 일부만 따르는 경우도 비율별로 계산합니다."));

add(h2("3-2. 대표 시나리오 결과 (스탠드 만석 14,151석·플로어 제외, 문 폭 2.35m 가정)"));
add(table([3000, 1650, 1650, 1700, 1746], [
  ["시나리오", "전원 퇴장", "90% 퇴장", "가장 긴 대기", "가장 긴 줄"],
  ["S0 기본 운영", "14.7분", "12.6분", "1분 35초 (동쪽 2-3문)", "456명"],
  ["S1 서쪽 게이트(2-1문) 폐쇄", "16.8분", "15.0분", "3분 18초 (복도)", "1,211명"],
  ["S2 3층 5분 늦게 퇴장", "17.8분", "15.2분", "48초", "197명"],
  ["S4 구역별 출구 배정(7개 구역)", "14.3분", "11.4분", "31초 (복도)", "191명"],
  ["S3 로이킴 공연 배치(약 8,000명)", "11.8분", "10.6분", "줄 없음", "-"],
], { firstCol: true }));
add(bullet("게이트 하나가 막히면 전원 퇴장은 약 2분 늦어지고, 병목이 복도로 옮겨가 가장 긴 대기가 두 배로 늘어납니다."));
add(bullet("3층을 5분 늦게 내보내면 전체 시간은 3분 늘지만 가장 긴 줄이 절반 이하로 줄어, 밀집 위험을 낮추는 쪽으로 판단할 수 있습니다."));
add(bullet("구역별 출구 배정(1·2·11·19·20구역 → 북쪽, 45·48구역 → 서쪽)은 시차 퇴장만큼 줄을 줄이면서 전원 퇴장은 오히려 0.4분 빨라집니다. 관객의 절반만 따라도 가장 긴 줄이 456명 → 317명으로 줄어, 안내 인력으로 따르는 비율을 높이는 것이 핵심입니다. 옮겨진 7개 구역도 50~66m를 더 걷는 대신 줄을 덜 서서 각자 6~45초 빨리 나가므로 '양보'가 아니라 '더 빠른 길'로 안내할 수 있습니다. 다만 관객이 천천히 나가는 날에는 줄이 없어 더 걷기만 하므로, 배정은 만석·동시 퇴장이 예상되는 날에만 켭니다."));
add(bullet("문 폭(1.8~2.35m)과 통과 속도(0.92~1.3명/초/m)를 바꾸면 전원 퇴장은 11.8~29.9분 범위에서 움직입니다. 화면은 이 범위를 함께 보여 줍니다."));
add(bullet([t("숫자는 흔들려도 순서는 같습니다. ", { bold: true }), t("문 폭·통과 속도·일어나는 시간을 바꾼 18가지 경우 중 줄이 생긴 7가지 모두에서 가장 막히는 곳은 동쪽, 다음은 서쪽이었고 북쪽은 줄이 없었습니다.")]));
add(bullet([t("줄은 관객이 몰려 나갈 때 생깁니다. ", { bold: true }), t("일어나는 시간을 0~20분 이상으로 넓히면 대부분 줄이 사라져, 비·막차·앙코르 직후처럼 몰리는 날을 대비하는 계획용입니다.")]));
add(img("ab.png", 620, "그림 5. 시나리오 비교: 서쪽 게이트 폐쇄(A)와 3층 5분 늦게 퇴장(B)"));
add(img("follow.png", 600, "그림 6. 구역별 출구 배정을 따르는 비율에 따른 가장 긴 줄"));

add(h2("3-3. 실제 공연과 맞춰 보기 (검증)"));
add(p("계산이 의도대로 되는지(손계산 시험 30개)와 현실과 맞는지를 나눠 확인했습니다. 현실 비교는 서로 다른 실측 3종으로 교차 확인했습니다(데이터 분석 정의석, 검증 보고서 v1). 11/20 회차는 공연이 끝나기 전부터 공원 인구가 줄어 다른 요인이 섞인 것으로 보고 보정에서 제외했습니다."));
add(table([2300, 3746, 3700], [
  ["실측", "확인한 사실", "계산과 비교"],
  ["실시간 인구 (로이킴 11/21·22, 5분 단위 59·65개 시각 직접 수집)", "종료 후 공원 인구 50% 감소 20.5·23.9분, 90% 40.8·43.3분 (순감소 4,500·6,750명)", "기본 가정(종료 후 0~10분에 일어남)은 50%·90% 11.5·15.5분으로 빠름. 출발 범위를 0~38분으로 보정하면 25.5·40.7분, 오차(RMSE)가 20.3분 → 2.9분으로 줄어듦. 한 날로만 맞추고 다른 날로 확인해도(11/21→11/22, 11/22→11/21) 곡선 차이가 0.31→0.08, 0.22→0.12로 줄어 과적합이 아님"],
  ["분 단위 출차 (2025년 대형 공연일)", "급증이 확인된 76일의 급증 지속 중앙값 65분, 급증 시작 후 50%·90% 35·55분. 주차장 출구가 분당 약 26대에서 막힘", "보정 모델은 첫 출차 후 20.8·36.0분으로 후반부가 약 19분 빠름 → 차까지 걷는 시간과 주차장 안 대기가 더 김(다음 개선 대상)"],
  ["지하철 승차 (2025년)", "올림픽공원역 5호선 초과 승차 정점: 금 22시대, 토 21시대, 일 20시대. 차량 출차 정점과 같은 시간대인 날 76일 중 56일. 공연 금요일 승차 하루 약 7,600명 증가(관람객의 약 61%)", "보정 모델도 로이킴 토·일 회차의 역 도착 정점을 같은 시간대(토 21시대, 일 20시대)로 예측. 역별 이동 비율로 사용"],
], { firstCol: true }));
add(img("truth.png", 620, "그림 7. 로이킴 공연 실측(점)과 계산(선) 비교: 퇴장 시작이 늦을 뿐 퍼져 나가는 모양은 맞음"));
add(p([t("해석: ", { bold: true }), t("실제 관객은 한꺼번에 일어나지 않고 공원에 머물다 흩어져, 보정된 조건에서는 문 앞 줄이 거의 생기지 않습니다. 반대로 관객이 한꺼번에 일어나는 기본 조건은 문 앞 줄이 가장 길게 생기는 '안전 쪽' 가정입니다. 그래서 병목·인력 계획은 기본 조건으로 세우고, 실측 보정은 전체 퇴장 시간과 역·주차장 도착 시간을 설명하는 데 씁니다.")]));
add(p([t("입장한 게이트로 나간다면? ", { bold: true }), t("로이킴 공연은 고정석 관객이 모두 북쪽 2-2문으로 입장했습니다(공식 입장 안내). 이들이 들어온 문으로 그대로 나간다고 두어도 90% 퇴장은 16.8분(공원 밖 도보 포함 약 22분)으로 실측 40분대에 못 미칩니다. 그래서 늦은 퇴장은 출구 쏠림보다 자리에서 일어나 공원을 떠나기까지의 시간 때문으로 봤습니다. 다만 이 경우 2-2문 쪽에 1,769명·약 3분 대기가 생겨, 입장 안내와 퇴장 안내를 따로 해야 하는 근거가 됩니다.")]));
add(p([t("다른 공연에도 맞는지: 조용필 3회(11/27~29). ", { bold: true }), t("로이킴에서 정한 0~38분 보정을 공연 전(11/25)에 고정해 두고, 관람객에게 받은 종료 시각으로 비교했습니다. 11/27·11/28은 보정 조건이 실측에 더 가까웠고(평균 차이 11.8·11.2%p, 기본 가정 30.3·28.1%p), 종료 시각을 앞뒤로 옮겨도 11/27은 11가지 모두, 11/28은 21가지 중 16가지에서 결론이 같았습니다. 같은 날 올림픽홀 공연이 30분 넘게 늦게 끝나면 그 전까지만 비교한다는 규칙을 미리 정해 두었고, 11/28은 이에 따라 21:00까지만 비교했습니다. 11/29는 올림픽홀 공연이 40분 늦게 끝나 종료 후 40분만 비교했는데, 이 구간에서는 기본 가정이 더 가까웠습니다(평균 차이 8.6%p, 보정 26.9%p). 관객이 자리에서 일어나는 시간은 공연마다 달라, 문 앞 줄은 몰려 나가는 기본 가정으로 계획하고 전원 퇴장 시간은 두 조건의 범위로 제시합니다(validation/).")]));

add(h2("3-4. 한계와 대응"));
add(table([3900, W - 3900], [
  ["한계", "대응"],
  ["공개 도면에 출입문·통로 유효 폭이 없음", "기관 문의 결과 추정값 사용(2026-11-23 회신). 문 폭·통과 속도 범위 결과를 함께 제시"],
  ["회차별 실제 관객 수·플로어 인원 미공개", "보도와 실시간 인구 감소량으로 추정(로이킴 약 8,000명). 플로어·구역별 인원은 예매 화면과 양도 글 좌석 사진으로 셈(로이킴 플로어 2,040명, 만석 가정)"],
  ["문별 병목은 직접 관측하지 못함", "전체 퇴장 시간은 실측으로 맞추고, 문별 결과는 기준값 기반 계산임을 화면·보고서에 표시"],
  ["비상 대피(화재 등)는 계산하지 않음", "평상시 공연 후 퇴장만 계산. 1층 게이트·신설 피난통로(N101)는 일반 퇴장 사용 여부가 확인되지 않아 제외했고, 비상 대피는 소방 피난계획을 따름"],
  ["공원 인구로는 '늦게 일어남'과 '문을 나와 공원에 머묾'(퇴근길 대기·사진·주차장 출차 대기 등)을 구별할 수 없음", "공원 밖까지 걷는 시간을 3~15분으로 바꾸면 보정값이 0~40분에서 0~20분까지 달라짐. 그래서 보정값은 전체 퇴장 시간에만 쓰고, 문 앞 줄은 몰려 나가는 기본 가정(0~10분)으로 판단"],
  ["플로어(1층) 통로·계단 길이와 폭은 도면에서 확인하지 못함", "플로어 블록을 칸으로 나눠, 칸마다 가까운 둘레 계단실로 가서 계단으로 2층 복도·게이트로 올라간다고 가정(계단 폭 4.8m, 길이 12~20m 추정). 1층 문은 일반 퇴장 사용이 확인되지 않아 닫아 둠(기관 문의 항목, 2026-11-26 회신: 가정값으로 처리). 공연마다 플로어 블록과 인원을 따로 넣어 계산"],
  ["위험한 밀도의 군중 거동은 재현하지 않음", "기준값 범위를 바꾸는 민감도 분석 제공, 계획용 추정임을 명시"],
], { firstCol: true }));

// 4. 활용 적절성

add(h1("4. 사례의 활용 적절성"));
add(p("이 도구는 기관이 개방한 데이터를 관객 편의가 아니라 기관 스스로의 안전 업무에 다시 쓰게 합니다. 기대하는 사회적 가치는 다음과 같습니다."));
add(table([2400, W - 2400], [
  ["대상", "기대 효과"],
  ["한국체육산업개발", "공연별 병목 출구와 안내 인력 배치를 숫자 근거로 결정. 재해대처계획의 인명피해 방지조치(관람객 밀집 관리) 근거 보강. 공개 데이터의 내부 활용 사례 확보"],
  ["대관 공연 기획사", "무대 배치와 좌석 판매 구역이 퇴장에 주는 영향을 공연 전에 확인하고 함께 협의"],
  ["관객", "좌석 구역만 고르면 배정 출구·예상 대기·역까지 걷는 시간을 확인. 모두 같은 안내를 따라도 쏠리지 않아 대기와 밀집 위험 감소"],
  ["지역사회", "공연 후 지하철역·주차장에 몰리는 시간을 분산해 주변 혼잡 완화(올림픽공원역은 종료 15~20분 뒤가 가장 붐빔)"],
], { firstCol: true }));
add(gap());
add(p([t("현장에서 쓰는 순서", { bold: true })], { keepNext: true, spacing: { after: 100, line: 300 } }));
add(table([2300, W - 2300], [
  ["시점", "하는 일"],
  ["공연 3~4주 전 (대관 확정)", "기획사에게 받은 무대 배치와 판매 구역을 공연 조건에 입력"],
  ["같은 날", "막히는 문과 시간대를 확인하고 안내 인력 배치표와 관객 안내 문구를 받음"],
  ["운영 회의", "게이트를 닫아야 하는 날(공사·출연자 동선)이나 층별 시차 퇴장을 시나리오로 비교"],
  ["공연 1주 전", "A4 보고서를 안전관리 회의 자료로 쓰고, 연말 재해대처계획의 인명피해 방지조치 근거로 첨부"],
  ["공연 다음 날", "공원 실시간 인구로 실제 퇴장 시간을 확인하고 다음 공연의 기준값 보정"],
], { firstCol: true }));
add(gap());
const [rw, rh] = SIZES["report.png"], [mw, mh] = SIZES["my.png"];
add(new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [W / 2, W / 2], rows: [new TableRow({ children: [
  new TableCell({ width: { size: W / 2, type: WidthType.DXA }, borders: { top: { style: BorderStyle.NONE }, bottom: { style: BorderStyle.NONE }, left: { style: BorderStyle.NONE }, right: { style: BorderStyle.NONE } },
    children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new ImageRun({ type: "png", data: fs.readFileSync(IMG + "report.png"), transformation: { width: 250, height: Math.round(rh * 250 / rw) } })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, children: [t("그림 8. A4 보고서(PDF 출력)", { size: 18, color: "5B6676" })] })] }),
  new TableCell({ width: { size: W / 2, type: WidthType.DXA }, borders: { top: { style: BorderStyle.NONE }, bottom: { style: BorderStyle.NONE }, left: { style: BorderStyle.NONE }, right: { style: BorderStyle.NONE } },
    children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new ImageRun({ type: "png", data: fs.readFileSync(IMG + "my.png"), transformation: { width: 163, height: Math.round(mh * 163 / mw) } })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, children: [t("그림 9. 관객 화면: 내 자리에서 나가는 길(19구역)", { size: 18, color: "5B6676" })] })] }),
] })] }));

// 5. 실현가능성

add(h1("5. 실현가능성 및 기타"));
add(h2("5-1. 추진 일정 및 개발·운영 계획"));
add(table([2300, W - 2300], [
  ["기간", "내용"],
  ["2026.11.16~19", "좌석·출입구 입력 자료 정리, 실시간 인구 수집기 구축, 계산 모델 v1 (완료)"],
  ["2026.11.20~22", "로이킴 공연 3회 실측 수집, 웹 화면 v1 (완료)"],
  ["2026.11.23~26", "1차 검증, 시나리오 비교, 3D 시각화, 안내 인력·안내 문구 기능 (완료)"],
  ["2026.11.27~29", [[t("조용필 공연 3회 실측 수집, 웹 공개 배포(11/30)")]]],
  ["2026.12~2027.상반기", "기관 담당자 시연과 의견 반영, 공연별 판매 구역 입력 간소화"],
  ["2027~2028", "올림픽홀·핸드볼경기장 등 다른 공연장으로 확장, 기관 보유 자료(출입문 계수 등)로 문별 보정"],
], { firstCol: true }));
add(gap());
add(p([t("팀 구성 ", { bold: true }), t("PM·개발·디자인 강동현, 데이터 분석 정의석, 데이터 입력값 이승원 (3명)")]));

add(h2("5-2. 서비스 유지 계획 (2028년까지 운영)"));
add(bullet([t("운영비 0원 구조: ", { bold: true }), t("서버·데이터베이스 없이 브라우저에서 계산하는 정적 웹이라 무료 정적 호스팅(GitHub Pages 등)만으로 운영됩니다. 3D 라이브러리도 함께 담아 외부 서비스가 바뀌어도 그대로 열립니다.")]));
add(bullet([t("쉬운 갱신: ", { bold: true }), t("좌석 수·문 폭·기준값은 CSV·JSON 파일 몇 개에 모여 있어, 좌석 배치가 바뀌거나 기관 확인값이 나오면 파일만 고치면 바로 반영됩니다.")]));
add(bullet([t("검증 자동화: ", { bold: true }), t("공연일 실시간 인구 수집은 GitHub Actions로 자동 실행되고, 계산 시험(Python·JavaScript)이 바뀔 때마다 돌아가 결과가 틀어지지 않게 지킵니다.")]));
add(bullet([t("공개 소스: ", { bold: true }), t("코드와 데이터를 공개해 기관이 직접 내려받아 내부망에서 쓰거나 다른 공연장으로 고쳐 쓸 수 있습니다.")]));

add(p([t("운영 절차", { bold: true }), t(" (누가, 언제, 무엇을)")], { spacing: { before: 120, after: 80 }, keepNext: true }));
add(table([1900, 2100, W - 4000], [
  ["언제", "누가", "할 일"],
  ["대관 확정 때", "공연장 안전관리 담당자", "기획사의 무대 배치·판매 구역·플로어 인원을 '공연 조건'에 넣고, 결과와 A4 보고서를 저장 (약 10분)"],
  ["공연 다음 날", "자동 수집 + 담당자 확인", "GitHub Actions가 모은 공원 인구로 실측 비교가 갱신됨. 차이가 크면 출발 시간 범위만 조정"],
  ["시설·좌석 변경 때", "담당자 또는 개발팀", "좌석 수·문 폭 확인값을 CSV 파일에 고치면 계산 시험이 자동으로 돌아 결과를 지킴"],
  ["매년 12월", "안전총괄책임자", "그해 공연 보고서를 모아 다음 해 재해대처계획의 인명피해 방지조치(밀집 관리·안내 인력) 근거로 첨부"],
  ["2028년까지", "개발팀", "오류 수정·브라우저 호환·기관 요청 반영 (서약서 6항 운영 협조)"],
], { firstCol: true }));

add(h2("5-3. 기관 데이터를 쓰며 발견한 점과 개선 제안"));
add(p("개방 데이터를 전수로 내려받아 확인하면서 찾은 점입니다. 기관이 데이터를 고치거나 설명을 더하면 이 도구뿐 아니라 다른 활용 서비스의 정확도도 함께 올라갑니다."));
add(table([2900, 3300, W - 6200], [
  ["발견한 점 (확인 방법)", "그대로 쓰면 생기는 문제", "개선 제안"],
  ["연계 데이터의 '방문객'이 주차대수의 3배(5,224건, 66.95%) 또는 5배(2,579건, 33.05%)와 정확히 일치 (7,803건 전수 비교)", "환산값을 실제 방문객으로 오해. 배수를 고르는 기준이 문서에 없음", "산식과 배수 기준을 데이터 설명에 명시하고, 실측 인원은 별도 항목으로"],
  ["'공연관람객수'가 같은 시간대 여러 공연의 합계로 기록됨 (공식 일정 122개 공연일·공연명 중 63개는 공연별 값 확인 불가)", "공연 하나의 관객 수를 알 수 없음", "공연·장소별로 나눠 기록하고 집계 단위(회차·일·행사) 표기"],
  ["입출차 API(2,411,225건)의 95.5%가 월별 데이터(3,091,265건)와 같은 기록", "두 자료를 합치면 같은 차량이 두 번 집계됨", "두 자료의 관계와 기간을 설명에 명시"],
  ["출차 기록에 주차장·주차면 코드가 없고 출구 차로(16종)만 있음", "주차장별 혼잡을 나눠 볼 수 없음", "주차구역 코드 추가"],
  ["평면도에 출입문·통로 유효 폭이 없음. 실명표의 '2,350'이 문 폭인지 불명 (2026-11-23 기관 회신: 추정값 사용)", "가장 큰 가정이 문 폭이라 결과가 11.8~29.9분 범위로 넓어짐", "피난 도면 수준의 문·통로 폭 표기"],
  ["개방 데이터에 공연 실제 종료 시각이 없음", "실측 비교의 기준 시각을 출차 급증으로 추정해야 함", "회차별 종료 시각, 가능하면 게이트별 실입장·출입문 계수 집계값 개방"],
], { firstCol: false }));

// ---------- 문서 ----------
const doc = new Document({
  creator: "KSPO DOME 공연 퇴장 안전 시뮬레이터 팀",
  title: "2026 공공데이터 활용 경진대회 기획서 - KSPO DOME 공연 퇴장 안전 시뮬레이터",
  styles: {
    default: { document: { run: { font: FONT, size: 21 } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 28, bold: true, color: NAVY },
        paragraph: { spacing: { before: 240, after: 140 }, keepNext: true, outlineLevel: 0,
          border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: NAVY, space: 4 } } } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 23, bold: true, color: PRIMARY },
        paragraph: { spacing: { before: 200, after: 100 }, keepNext: true, outlineLevel: 1 } },
    ],
  },
  numbering: { config: [
    { reference: "dot", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 360, hanging: 240 } } } }] },
    { reference: "num", levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 400, hanging: 280 } } } }] },
  ] },
  sections: [
    // 표지: docs/proposal/cover/cover.html을 A4로 찍은 사진(요약 1장·상세 10장 분량과 별개)
    { properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 0, bottom: 0, left: 0, right: 0, header: 0, footer: 0 } } },
      children: [new Paragraph({ spacing: { before: 0, after: 0 }, children: [new ImageRun({ type: "jpg", data: fs.readFileSync(IMG + "cover.jpg"), transformation: { width: 793, height: 1121 } })] })] },
    { properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1080, bottom: 1080, left: 1080, right: 1080 } } },
      children: [new Paragraph({ children: [t("o 기획 요약서 (1장 이내)", { bold: true, color: "5B6676" })], spacing: { after: 120 } }), ...summary] },
    { properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1080, bottom: 1080, left: 1080, right: 1080 }, pageNumbers: { start: 1 } } },
      footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [t("상세 기획서  ", { size: 16, color: "8A93A2" }), new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 16, color: "8A93A2" })] })] }) },
      children: [new Paragraph({ children: [t("o 상세 기획서 (10장 이내)", { bold: true, color: "5B6676" })], spacing: { after: 120 } }), ...detail] },
  ],
});
Packer.toBuffer(doc).then((b) => { fs.writeFileSync(__dirname + "/기획서_초안.docx", b); console.log("ok"); });
