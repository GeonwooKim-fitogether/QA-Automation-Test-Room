"""출발 전 확인(㉠) — 실행기 밖의 별도 프로세스로 돌린다 (R&D 초안 2026-12-08, 총괄 ① · QA 12-08 조건 1 · Red A 12-08 조건 1).

왜 별도 프로세스인가: 실행기 안의 스레드로 live_raw 를 읽으면 서보가 켜진 채 2 ms 주기 스레드와 같은 GIL 을 나눠 써서 주기가 밀릴 수
있다. 그래서 실행기는 이 확인을 낮은 우선순위(BELOW_NORMAL)의 자식 프로세스로 띄우고, 기다리는 동안 자기 계획 시각 기다림을 그대로
돈다. 측정으로 작다고 나와도 프로세스 분리는 유지한다(총괄 12-08 결정).
자식은 tools/depart_check.py 다 — 판정은 gps_source_check(f1557c1a) 의 check() 그대로이고, live_raw 는 파일 꼬리에서 sec 구간만
읽으며(통째 읽기 금지), 자기 메모리를 작업 개체로 묶는다(Red A 조건 1). 스레드는 쓰지 않으므로 Abort 뒤 남아 도는 것이 없다.

Check(expect, skip) 가 자식을 띄운다. poll() 은 도는 동안 None, 끝나면 결과 dict. stop() 은 자식을 끝낸다(시간 넘김 · 예외 때).
판정은 확인 도구의 끝 코드 그대로다 — 이 파일은 판정을 바꾸지 않는다. 읽기만(data/live_raw) · 장비 명령 없음.
돌려주는 dict: code(0 통과 · 1 실제 하늘 · 2 통과 아님 · None 못 읽음) · head · why · nofix · sky · scene(장면으로 위치 잡은 셀)
 · expect · lines(최대 40줄) · pid · rc · scene_lag(장면 늦음 — lag_s · n · lo · hi · spread, 못 쟀으면 error, 줄이 없으면 칸 없음).

장면 늦음(총괄 12-08 채택 scene_lag_fix_1208.md): Check 에 play_wall(재생 명령 PC 시각) · scene_start(장면 시작 UTC)를 주면 자식에
--play-wall · --scene-start 를 넘기고, 자식이 찍은 '장면 늦음 …' 줄을 scene_lag 로 읽는다. 받을지(범위 · 흩어짐 · 셀 수)는 move_list 가 정한다.
scene_start(이름) 는 data/scenes/<이름>/scene.json 의 start_utc 를 읽는다 — 없으면 None(run_motion 이 시작 전에 거부).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]
TOOL = BENCH / "tools" / "depart_check.py"       # 꼬리 읽기 · 메모리 상한 — 판정은 gps_source_check.check 그대로
# Windows 만 있는 값 — 다른 곳(시험)에서는 0
LOW_PRIO = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
OWN_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)   # 창의 Ctrl+C 가 이 자식에 가지 않게 — 끝내는 것은 실행기가 한다
SCENES = BENCH / "data" / "scenes"
LAG_RE = re.compile(r"^장면 늦음 (-?[\d.]+)초 · 셀 (\d+) · 셀 중앙 (-?[\d.]+) ~ (-?[\d.]+)")


def scene_start(name: str, scenes: Path | None = None) -> float | None:
    """장면 시작 UTC(epoch 초) — data/scenes/<이름>/scene.json 의 start_utc. 못 읽으면 None."""
    try:
        d = datetime.fromisoformat(json.loads(((scenes or SCENES) / name / "scene.json").read_text(encoding="utf-8"))["start_utc"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def command(expect: int, skip: set[int], sec: float = 60.0, py: str | None = None,
            play_wall: float | None = None, scene_start: float | None = None) -> list[str]:
    cmd = [py or sys.executable, "-X", "utf8", str(TOOL), "--expect", str(expect), "--sec", f"{sec:g}"]
    if skip:
        cmd += ["--skip", ",".join(str(s) for s in sorted(skip))]
    if play_wall is not None and scene_start is not None:
        cmd += ["--play-wall", f"{play_wall:.6f}", "--scene-start", f"{scene_start:.3f}"]
    return cmd


class Check:
    """출발 전 확인 자식 하나. 출력은 임시 파일로 받는다(파이프가 차서 자식이 멈추는 일이 없게)."""

    def __init__(self, expect: int, skip: set[int], sec: float = 60.0, popen=subprocess.Popen,
                 play_wall: float | None = None, scene_start: float | None = None):
        self.expect = expect
        self.out = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
        self.p = popen(command(expect, skip, sec, play_wall=play_wall, scene_start=scene_start), cwd=str(BENCH / "tools"),
                       stdout=self.out, stderr=subprocess.STDOUT,
                       stdin=subprocess.DEVNULL, creationflags=LOW_PRIO | OWN_GROUP)
        self.res: dict | None = None

    def poll(self) -> dict | None:
        if self.res is not None:
            return self.res
        rc = self.p.poll()
        if rc is None:
            return None
        self.out.seek(0)
        self.res = parse(self.out.read(), rc, self.expect)
        self.res["pid"] = self.p.pid
        self.out.close()
        return self.res

    def stop(self) -> None:
        """아직 돌면 끝낸다 — 읽기만 하는 자식이라 바로 끝내도 남는 것이 없다."""
        if self.p.poll() is None:
            self.p.kill()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                pass
        if not self.out.closed:
            self.out.close()


def parse(text: str, rc: int | None, expect: int) -> dict:
    """gps_source_check 출력 — 첫 줄 '<시각> 끝 코드 N', 그다음 머리줄 · 까닭줄 · 셀마다 한 줄."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    said = bool(lines) and lines[0].rstrip().endswith(f"끝 코드 {rc}")    # 도구가 직접 낸 끝 코드인가 — 파이썬 오류도 끝 코드 1 이다
    if said:
        lines = lines[1:]
    code = rc if said and rc in (0, 1, 2) else None
    res = {"code": code, "rc": rc, "expect": expect, "head": lines[0] if lines else "", "why": lines[1] if len(lines) > 1 else "",
           "nofix": cells_with(lines, "위치 없음"), "sky": cells_with(lines, "실제 하늘"), "scene": cells_with(lines, "장면"),
           "lines": lines[:40]}
    tail = next((ln for ln in reversed(lines) if ln.startswith("꼬리 읽기")), None)
    if tail:                                         # depart_check 가 읽은 양 · 걸린 시간 · 최대 메모리
        res["read"] = tail
    lag = next((ln for ln in lines if ln.startswith("장면 늦음")), None)
    if lag:                                          # 장면 늦음 — 없으면 칸이 없다(move_list 가 '못 잼'으로 멈춘다)
        m = LAG_RE.match(lag)
        res["scene_lag"] = ({"lag_s": float(m[1]), "n": int(m[2]), "lo": float(m[3]), "hi": float(m[4]),
                             "spread": round(float(m[4]) - float(m[3]), 3)} if m else {"error": lag[:200]})
    if code is None:
        res["error"] = f"확인 도구 끝 코드 {rc} — " + (lines[-1][:200] if lines else "출력 없음")
    return res


def cells_with(lines: list[str], tail: str) -> list[int]:
    """'10694  위치 없음' · '10781  … 실제 하늘' 처럼 셀 번호로 시작해 tail 로 끝나는 줄의 셀 번호."""
    out = []
    for ln in lines[1:]:
        head = ln.split(maxsplit=1)[0] if ln.strip() else ""
        if head.isdigit() and ln.rstrip().endswith(tail):
            out.append(int(head))
    return out
