"""GNSS-MOVE · GNSS 레일 시험 실행기 — 레일과 같은 속도로 움직이는 LabSat 장면을 함께 틀고 100 · 300 · 500 · 1000 · 1400 mm/s 각 N번, 끝나면 정지 장면으로 되돌리고 셀 기록 받기.
장면은 위성-12(S06 ~ S11, 2026-11-13 ~), 프리셋은 RUN-CONST_v<속도>a8000 (qc_round.CONST_SCENES). 2.0 m/s 만 구간 1,200 mm.
2.0 m/s 는 판정 속도가 아니다(2026-11-17 — 등속 구간 0.35초라 운전마다 ±70 mm/s 로 흩어진다). 따로 돌릴 때만 --speeds 2000.
속도마다 장면을 바꾸면 셀이 그 장면에서 위치를 잡을 때까지 기다린다(qc_round.gps_ready — 5분까지, 90초에 못 잡은 셀만 재부팅).
준비 · 마무리 · 받기는 run_common.run 이 tools/qc_round.py 로 한다. 운전 부분(drive)은 묶음 실행기(qc_bundle.py)도 부르고, 함께 돌리면 늘 맨 끝이다.
결과: data/GNSS-MOVE_<날짜>[꼬리표]/v<속도>/runs.json · run.log · summary.json · tap.log, 받은 셀 기록 data/ftg_y_<시각>
판정: pv4_shift.py GNSS-MOVE --runs <폴더>/v300/runs.json --truth <장면>_truth.csv --scene S07_Move300 --ftg <셀 기록> (protocol_v4.py GNSS-MOVE 를 그대로 부른다).
  합불은 GPS 원값 속도(gps_move — 셀 기록의 등속 구간 가운데 표본, 오차 mm/s)와 신호 세기(cn0_sim)로 본다. 그래서 --ftg 를 꼭 준다
  (없으면 실시간 신호로 계산하고 src 에 live 로 남는다). IMU 판정을 거친 속도(ftg_move · ftg_on · ftg_dist)는 참고값이다.
  GPS 원값 위치를 레일 정답과 비교하는 항목은 판정 도구에 아직 없다.
2026-11-12 까지 FIRMWARE-2 로 부르던 운전이다. 2026-11-13 까지는 위성-6 장면(S03 · S04 · S05)과 프리셋 RUN-CONST_v<속도>(가속도 0.5 m/s²)로 돌았다.
속도마다 첫 운전은 판정에서 뺀다 — 첫 번에는 모터 지연을 추정값(5.3초)으로 써서 레일이 장면보다 먼저 출발한다.
시작점이 앞 속도와 다르면(2.0 m/s 는 250 mm) 첫 운전이 시작점까지 자리를 먼저 옮긴다 — 그 운전은 횟수에 넣지 않고 한 번 더 돈다(runs.json 의 moved_to_start).
사용: python -X utf8 gnss_move_run.py [--n 10] [--speeds 100,300,500,1000,1400] [--layout Y-shift] [--rows 1,3] [--tag 꼬리표] [--no-extract]
첫 운전 확인(속도 하나 1회): python -X utf8 gnss_move_run.py --speeds 300 --n 1 --tag _first"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_common as RC  # noqa: E402

TEST = "GNSS-MOVE"


def add_options(ap) -> None:
    default = ",".join(map(str, RC.Q.CONST_SPEEDS))
    ap.add_argument("--speeds", default=default, help=f"GNSS-MOVE 속도 mm/s, 쉼표로 (기본 {default}). 첫 운전 확인은 --speeds 300 --n 1")
    ap.add_argument("--rows", default="", help="셀을 꽂은 행(배치 파일 columns 의 몇 번째 줄). 1,3 이면 배치-12(DOCK-12), "
                                               "비우면 독 전체(배치-24, DOCK-24). 행을 주면 그 행의 칸 수만큼 셀이 들려야 시작한다")
    ap.add_argument("--still45", action="store_true", help="정지 45초 장면으로 돈다(2026-11-18 ~) — 장면 S12 ~ S16 · 프리셋 RUN-CONST_v<속도>a8000c<왕복 수>. "
                                                            "다섯 속도 모두 된다(qc_round.CONST_SCENES_S45)")


def scenes(a) -> dict:
    """이번 실행의 장면 표 — 보통은 위성-12 장면(S06 ~ S11), --still45 면 정지 45초 장면(S12 ~ S16)."""
    return RC.Q.CONST_SCENES_S45 if getattr(a, "still45", False) else RC.Q.CONST_SCENES


def dock(a) -> str:
    """배치 칸 — 사람이 꽂은 행을 --rows 로 받아 적는다. 실행기는 셀이 어느 칸에 있는지 모른다(대수만 확인한다 — expected_cells)."""
    n = len(RC.Q.layout_columns(a.layout))
    rows = [int(x) for x in a.rows.split(",") if x.strip()] or list(range(1, n + 1))
    return "DOCK-12" if rows == [1, 3] else "DOCK-24" if rows == list(range(1, n + 1)) else f"독 {','.join(map(str, rows))}행"


def expected_cells(a) -> int | None:
    """--rows 로 정한 독 위 대수(행마다 칸 수) — 레일 준비가 위치 잡기 기준과 들리는 셀 수 확인에 쓴다. 독 전체면 None(세기만 한다).
    2026-11-16 배치-12 로 띄우고 독 위에 23대가 있었는데 그대로 돌았다 — 그 뒤로 대수가 다르면 모터 전에 멈춘다."""
    rows = [int(x) for x in a.rows.split(",") if x.strip()]
    if not rows:
        return None
    cols = RC.Q.layout_columns(a.layout)
    return sum(len(cols[r - 1]) for r in rows)


def speeds(a) -> list[int]:
    return [int(x) for x in a.speeds.split(",") if x.strip()]


def check(a) -> None:
    table = scenes(a)
    for v in speeds(a):
        if v not in table:
            raise SystemExit(f"GNSS-MOVE {v} mm/s 의 장면이 없다 — 있는 것: {sorted(table)}")
        scene, truth, preset = table[v]
        if not truth.exists() or not (RC.Q.run_rail.PRESETS / f"{preset}.json").exists():
            raise SystemExit(f"GNSS-MOVE {v} mm/s 의 장면 정답 파일 · 승인 프리셋이 없다 ({truth.name} · {preset}.json)")


def tap_minutes(a) -> float:
    return 20.0 * a.n * len(speeds(a)) / 3     # 10번 · 세 속도에 200분(여섯 속도 400분) — 11-10 에 50분으로 걸어 500 mm/s 6번째에서 실시간 기록이 끊겼다


def conditions(a) -> dict:
    """이 실행기가 실제로 쓰는 조건 모듈 값 — summary.json 의 run · src · sat · gps · att · dock (qc-tests.md 1-1절).
    장면은 위성-12(S06 ~ S11 — 속도마다 쓴 장면 이름은 summary 의 v<속도>.scene). 레일 준비(qc_round.rail_prep)가 감쇠 0 을 건다.
    배치는 --rows 로 받은 값이다(기본 독 전체)."""
    return RC.qc_ids.conditions(run="RUN-CONST", src="SRC-LABSAT", sat="SAT-12", gps="GPS-SYNC", att="ATT-0", dock=dock(a))


def drive(rec, say, ls, tap, a):
    """운전만 — 속도마다 장면을 바꾸고 위치를 다시 잡은 뒤 n 번. 정지 장면으로 되돌리기는 마무리(rail_finish)가 한다.
    (코드, 실시간 기록)을 돌려준다 — 장면을 바꿀 때 실시간 기록을 다시 켤 수 있어서 돌려준다."""
    rc = 0
    for v in speeds(a):
        scene, truth, preset = scenes(a)[v]
        got, tap = RC.Q.gps_ready(ls, scene, say, tap, a.tap_test, rec.out, tap_minutes(a))
        rec.summary[f"v{v}_gps_fixed"] = got
        rec.save()
        if got is None:
            say(f"{scene} 에서 위치를 못 잡아 멈춘다")
            return 1, tap
        t0 = time.time()
        rc, tap = run_speed(rec, say, ls, tap, a, v, scene, preset)
        rec.summary[f"v{v}"] = {"rc": rc, "scene": scene, "truth": str(truth), "preset": preset, "from": t0, "to": time.time()}
        rec.save()
        say(f"{TEST} 속도 {v} mm/s 끝 · 코드 {rc}")
        if rc != 0:
            break
    return rc, tap


def counted(runs: list) -> int:
    """runs.json 에서 횟수에 든 운전 수 — 정상으로 끝난 운전 중 시작점까지 자리를 옮긴 첫 운전은 빼고 센다(run_rail.run_scene_sync 와 같은 규칙)."""
    n, extra = 0, False
    for r in runs:
        if r.get("rc") != 0:
            continue
        if r.get("moved_to_start") and not extra:
            extra = True
            continue
        n += 1
    return n


def run_speed(rec, say, ls, tap, a, v: int, scene: str, preset: str, max_reboots: int = 5):
    """한 속도를 n 번 — 운전 뒤 위치를 못 잡고 남은 셀이 있으면(run_rail 코드 STUCK) 그 셀만 재부팅하고, 장면에서 위치를 다시 잡은 뒤
    남은 횟수를 이어 간다(2026-11-19 사용자 결정 — LabSat 되감기 뒤 위치를 잃은 셀). 이어 갈 때는 앞 운전에서 잰 출발 지연을 넘긴다.
    재부팅이 max_reboots 번을 넘으면 멈춘다. (코드, 실시간 기록)을 돌려준다."""
    out = rec.out / f"v{v}"
    rp = out / "runs.json"
    lead, reboots = None, 0
    while True:
        runs = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else []
        left = a.n - counted(runs)
        if left <= 0:
            return 0, tap
        args = [TEST, "--n", str(left), "--out", str(out), "--scene", scene, "--preset", preset, "--stuck-exit"]
        if lead is not None:
            args += ["--lead", f"{lead:.3f}"]
        rc = RC.Q.run_rail.main(args)
        if rc != RC.Q.run_rail.STUCK:
            return rc, tap
        runs = json.loads(rp.read_text(encoding="utf-8"))
        last = runs[-1]
        if last.get("t_first_move") and last.get("t_motor_cmd") and not last.get("moved_to_start"):
            lead = last["t_first_move"] - last["t_motor_cmd"]
        reboots += 1
        rec.summary.setdefault(f"v{v}_stuck", []).append({"run": last.get("i"), "cells": last.get("stuck")})
        rec.save()
        if reboots > max_reboots:
            say(f"속도 {v} mm/s — 위치를 못 잡은 셀 재부팅이 {max_reboots}번을 넘어 멈춘다")
            return 1, tap
        say(f"속도 {v} mm/s {last.get('i')}번째 뒤 위치를 못 잡은 셀 {last.get('stuck')} — 재부팅하고 이어 간다({reboots}/{max_reboots})")
        RC.Q.stop_tap(tap)
        RC.Q.reboot(last.get("stuck") or [], say, expect=None, storage_check=False)   # 시험 중 못 잡은 셀만
        tap = RC.Q.start_tap(a.tap_test, tap_minutes(a), rec.out / "tap.log")
        time.sleep(8)
        got, tap = RC.Q.gps_ready(ls, scene, say, tap, a.tap_test, rec.out, tap_minutes(a))
        if got is None:
            say(f"{scene} 에서 위치를 못 잡아 멈춘다")
            return 1, tap


def main(argv=None) -> int:
    return RC.run([TEST], argv, __doc__)


if __name__ == "__main__":
    raise SystemExit(main())
