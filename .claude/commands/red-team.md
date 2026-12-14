---
description: 적대 검증 수동 호출 — PR 번호나 기획 문서 경로를 받아 CC-레드팀(별도 세션·opus·블라인드)으로 ① 기획 검토 단계 또는 ② 개발 결과 검토 단계 공격을 돌리고 공격 카드를 보여준다. 편집·병합·라벨·리뷰는 하지 않는다.
argument-hint: <PR 번호 | planning 문서 경로> [plan|dev]
---

# /red-team — 적대 검증 수동 호출

> 한 줄 요지: 자동 루프 연결 전이나 다시 확인할 때 **사람이 직접 검토 단계 공격을 한 번 돌린다.** 정본은 원장 [`ledger.md`](../rules/ledger.md) 부록 C 검토 단계 줄이다.

## 1. 인자 판정

| 인자 | 검토 단계 | 실행 |
|---|---|---|
| PR 번호 + `plan`, 또는 변경 파일이 모두 `planning/` | ① 기획 | `pwsh -File scripts/Run-RedTeam.ps1 -Gate Plan -Pr <번호>` |
| PR 번호 + `dev`, 또는 그 밖의 PR | ② 개발 결과 | `pwsh -File scripts/Run-RedTeam.ps1 -Gate Dev -Pr <번호>` |
| `planning/` 문서 경로(PR 없음) | ① 기획 | 메인 세션이 `red-team` 서브에이전트에 그 문서와 `standards/planning.md`만 넘김 |

- Windows PowerShell 5.1이면 `pwsh` 대신 `powershell`을 쓴다.
- `tier:low` PR의 ②는 생략 대상이다(스크립트가 `skipped`로 끝냄).

## 2. 절차

1. 해당 기준서(`standards/planning.md` 또는 `standards/quality.md`)가 있는지 먼저 본다. 없으면 실행하지 않고 "G1 기준서 선행 미충족"으로 보고한다.
2. 위 표대로 실행한다. 댓글 게시(`-PostComment`)는 사용자가 요청할 때만 붙인다.
3. 마지막 줄 `REDTEAM_SUMMARY {json}`의 `verdict`·`runDir`를 읽고 `report.md`의 공격 카드를 그대로 보여준다.
4. ①이 `fail`이면 CC-기획 반박문을 받아 `-Gate Arbiter -AttackFile <runDir>\report.md -RebuttalFile <반박문>`으로 심판을 돌린다.

## 3. 하지 않는 일

- 작성 세션 기록·PR 본문을 레드팀에 넘기기(블라인드 위반)
- 편집·커밋·병합·라벨 변경·PR 리뷰
