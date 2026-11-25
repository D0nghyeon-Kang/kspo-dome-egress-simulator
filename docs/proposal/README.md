# 기획서(Word) 초안 만들기

공모 양식의 기획서 부분(기획 요약서 1장 + 상세 기획서 10장 이내)을 Word로 만듭니다.

```bash
cd docs/proposal && node build.js   # → 기획서_초안.docx
```

- 내용은 `build.js` 안에 있습니다. 노란 칸(highlight)은 나중에 채울 곳입니다(배포 주소, 영상 링크, 조용필 검증).
- 그림: `img/`. 화면 캡처는 `shots.py`(웹을 8765 포트로 띄운 뒤), 번호 설명은 `annot.py`, 구조 그림은 `diagram.html`을 캡처해서 만듭니다.
- 디자인 원본: Figma 'KSPO DOME 퇴장 안전 시뮬레이터 - 와이어프레임 (복사)' 파일의 '디자인 v2' 페이지(색·글자 기준, 공통 부품, 관객 화면, 슬라이드, 영상 카드, 구조도). 파일 키 kW33Y0hwDcMeSUf4OTkYfd.
