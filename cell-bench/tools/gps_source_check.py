"""셀이 LabSat 장면을 잡았나, 실제 하늘을 잡았나 — 셀 GPS 시각 − PC 시각으로 가린다 (R&D 2026-12-04, 장비 명령 없음).

왜: 12-04 now3 회차에서 시험 도중(13:20:23 쯤) 24대가 함께 LabSat 을 놓치고 실제 하늘(시험실 GPS 중계기 등)을 잡아, 감쇠 25단계가 모두
LabSat 값이 아니었다. LabSat 장면은 지난 날짜의 GPS 시각을 낸다 → 셀 GPS 시각이 PC 보다 1일 넘게 늦다(S01 −1214 · S09 −37 · S17 ~ S22 약 −5일).
실제 하늘이면 차이가 0일이다.

읽기만 한다: 실시간 기록기가 쓰는 data/live_raw 의 '<시각>.bin'(실행기) · '<시각>_keep.bin'(live_keeper, Red A 12-04 ①)을 읽는다.
파일 이름 앞 15자가 시작 시각이다. UDP 포트를 잡지 않고 protocol_v4.py 는 고치지 않는다(read_raw · parse_gps · FIX_MODES 만 빌려 씀).
위치를 잡은 뒤 최소 3분 지나서 돌린다(QA 12-04: 재부팅 직후 1분 창은 장면이었는데 30초 뒤 실제 하늘로 바뀌었다).

  (장비 venv, cell-bench\tools 에서) ..\..\.venv\Scripts\python.exe -X utf8 <이 파일> --expect <위치를 잡아야 할 셀 수> [--skip 10781] [--weak]
                                       [--sec 60] [--at "2026-12-04 13:30:00"] [--data <live_raw 폴더>]
끝 코드(Red A 12-04 ②):
  1 = 실제 하늘 표본(셀 GPS 시각 − PC 시각 1일 아래)이 한 셀이라도 하나 이상 → 늘 멈춤.
  0 = 통과. 시작 확인 · 약한 신호 아닌 시험: 장면 날짜로 위치 잡은 셀 수 = --expect 이고 '위치 없음' 셀이 0 일 때만.
      --weak(약한 신호 단계 1분 확인): 위치를 놓친 셀은 허용 — 실제 하늘 표본만 없으면 0.
  2 = 통과 아님(기록 없음 · 위치 잡은 셀 없음 · 장면 셀 수가 --expect 와 다름 · 위치 없음 셀 있음).
"""
from __future__ import annotations

import argparse
import statistics as st
import sys
import time
from datetime import datetime
from pathlib import Path

TOOLS = Path(r"C:\Dev\dynamic-bench\cell-bench\tools")
DATA = Path(r"C:\Dev\dynamic-bench\cell-bench\data\live_raw")
SKY_DAYS = 1.0          # |셀 GPS 시각 − PC 시각| 이 1일 아래면 실제 하늘


def live(t0: float, t1: float, data: Path) -> dict[int, list]:
    """t0 ~ t1 셀 라이브 패킷 {시리얼: [(수신 시각, Gps)]} — protocol_v4.live 와 같되 '_keep' 파일도 읽는다."""
    sys.path.insert(0, str(TOOLS))
    import protocol_v4 as P
    out: dict[int, list] = {}
    for f in sorted(data.glob("*.bin")):
        try:
            start = datetime.strptime(f.stem[:15], "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            continue
        if start > t1 or f.stat().st_mtime < t0:
            continue
        for x, d in P.read_raw(f):
            if t0 <= x <= t1:
                g = P.parse_gps(d)
                if g:
                    out.setdefault(g.serial, []).append((x, g))
    return out


def fixed(pk: list) -> list:
    sys.path.insert(0, str(TOOLS))
    import protocol_v4 as P
    return [(x, g) for x, g in pk if g.fix in P.FIX_MODES and (g.lat_deg, g.lon_deg) != (0.0, 0.0)]


def check(t1: float, sec: float, skip: set[int], expect: int | None, weak: bool, data: Path) -> tuple[int, list[str]]:
    cells = live(t1 - sec, t1, data)
    lines, sky, scene, nofix = [], [], [], []
    for s in sorted(cells):
        if s in skip:
            continue
        d = [(x - g.utc) / 86400 for x, g in fixed(cells[s]) if g.utc]
        if not d:
            nofix.append(s)
            lines.append(f"{s}  위치 없음")
            continue
        n_sky = sum(1 for x in d if abs(x) < SKY_DAYS)          # QA 12-04: 실제 하늘 표본이 하나라도 있으면 실제 하늘
        (sky if n_sky else scene).append(s)
        lines.append(f"{s}  셀 GPS 시각 − PC 시각 중앙 {-st.median(d):+.2f}일 · 실제 하늘 표본 {n_sky}/{len(d)}  {'실제 하늘' if n_sky else '장면'}")
    head = (f"{datetime.fromtimestamp(t1 - sec):%H:%M:%S} ~ {datetime.fromtimestamp(t1):%H:%M:%S} · 셀 {len(cells)}대(뺀 셀 {len(skip & set(cells))}) · "
            f"장면 {len(scene)} · 실제 하늘 {len(sky)} · 위치 없음 {len(nofix)} · 기대 {expect if expect is not None else '—'}{' · 약한 신호' if weak else ''}")
    if not cells:
        return 2, [head, "통과 아님 — 이 구간 실시간 기록이 없다(기록기가 도는지 본다)"]
    if sky:
        return 1, [head, f"멈춤 — 실제 하늘을 잡은 셀: {' · '.join(map(str, sky))} (중계기 꺼짐 · LabSat 선 · 감쇠기 접속 확인)"] + lines
    if weak:
        return 0, [head, "통과(약한 신호) — 실제 하늘 표본 없음 · 위치를 놓친 셀은 허용"] + lines
    if not scene:
        return 2, [head, "통과 아님 — 위치 잡은 셀이 없다"] + lines
    if nofix or len(scene) != expect:
        why = [f"위치 없음 {' · '.join(map(str, nofix))}"] if nofix else []
        if len(scene) != expect:
            why.append(f"장면 셀 {len(scene)} ≠ 기대 {expect}")
        return 2, [head, "통과 아님 — " + " · ".join(why)] + lines
    return 0, [head, f"통과 — 기대 {expect}대 모두 장면 날짜(LabSat)로 위치"] + lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", type=int, help="장면으로 위치를 잡아야 할 셀 수(뺀 셀 제외) — --weak 가 아니면 꼭 준다")
    ap.add_argument("--weak", action="store_true", help="약한 신호 단계 중 1분 확인 — 위치 놓침 허용, 실제 하늘만 멈춤")
    ap.add_argument("--sec", type=float, default=60.0)
    ap.add_argument("--at", help="지난 기록을 볼 때 끝 시각 'YYYY-MM-DD HH:MM:SS'(없으면 지금)")
    ap.add_argument("--skip", default="", help="뺄 셀 번호 쉼표 목록")
    ap.add_argument("--data", default=str(DATA), help="live_raw 폴더")
    a = ap.parse_args()
    if a.expect is None and not a.weak:
        ap.error("--expect 가 필요하다(약한 신호 단계 1분 확인만 --weak 로 뺀다)")
    t1 = datetime.strptime(a.at, "%Y-%m-%d %H:%M:%S").timestamp() if a.at else time.time()
    rc, out = check(t1, a.sec, {int(x) for x in a.skip.split(",") if x.strip()}, a.expect, a.weak, Path(a.data))
    print(f"{datetime.now():%H:%M:%S} 끝 코드 {rc}")                 # 반복 줄에서도 끝 코드가 보이게(QA 12-04 참고)
    print("\n".join(out))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
