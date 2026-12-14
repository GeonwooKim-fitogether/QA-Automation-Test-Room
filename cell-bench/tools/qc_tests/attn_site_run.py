"""자리별 · 감쇠별 측정 실행기(SITE-ATTN) — 레일 자리마다 LabSat 감쇠를 단계로 바꾸며 셀 C/N0 · 위성 수를 남긴다.

QC 시험이 아니라 시험 장소 확인 측정이다(독 자리 · 감쇠를 고르는 데 쓴다 — qc_ids 의 QC 목록에 넣지 않는다).
2026-11-27 간섭 측정(EMI_20261127_B/emi_measure.py) · 2026-11-30 자리별 감쇠(ATTN_SITE_20261130/attn_site.py, 총괄)를 실행기 준비 단계 위로 옮겼다.
그 두 스크립트는 준비 단계를 손으로 다시 짜다 저장량 확인을 빠뜨렸고(11-30 첫 시도에서 독 셀 10대가 가득 찬 채 멈춤),
레일 이동이 'ConfigMapError' 로 서도 다시 띄우지 않았다. 여기서는 준비와 이동을 공통 함수로만 한다.

순서(모두 장비를 움직이기 전에 멈출 수 있다):
  1. 장비 확인 — 드라이브 점검(run_rail.drive_ok) · LabSat 응답 · 입회 표지가 걸리는 시간보다 오래 남았나
  2. 레일 라운드 잠금(drive_lock.take_round) → 독 플러그 끔 → 저장량 확인(qc_round.storage_ready: 120 MB 이상 받고 비움)
  3. 실시간 셀 목록을 정하고(--ref 기준 셀과 독 배치 셀(--rows, --skip 은 뺌)이 다 있어야 한다 — 없으면 가득 참을 안내하고 멈춤) qc_round.reboot(목록, expect=목록 대수) — 세트 밖 셀까지 저장량 · 돌아온 대수 확인
  4. 정지 장면 재생 · 감쇠 0 → 정한 셀이 모두 위치를 잡을 때까지(6분, 90초에 못 잡은 셀만 다시 깨움)
  5. Red팀 통과 표지(<기록 폴더>/RED_PASS)를 기다린다(--no-red-gate 로 끔) — 2026-11-30 사용자: 장비 실행 전 Red팀 관문
  6. 자리마다 run_rail.goto_retry(통신 오류만 다시 띄움) → 감쇠 단계마다 기다림 + 측정, 처음 자리에서 평평하면(포화) 멈춤
  7. 끝 — 감쇠 0 · LabSat 멈춤 · 실시간 기록 끔 · 독 플러그 켬 · 잠금 놓음
기록: <data/SITE-ATTN_<날짜><꼬리표>>/ run.log · samples.jsonl(2초마다 qc_now 셀 칸) · windows.json(label · pos_mm · attn_db · t0 · t1 · cn0_median)
      · summary.json(장비 확인 · 저장량 · 정한 셀 · 기준 셀 · 계획) · goto_<mm>.log
사용: python -X utf8 cell-bench/tools/qc_tests/attn_site_run.py --ref 10683,10684,10686,11620 [--tag _A]
      [--positions 900,150,1650] [--attn 0,6,12,18,24,31] [--check-attn 0,18,31] [--flat-db 3] [--settle 30 --wait 20 --hold 120] [--park 900]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import qc_round as Q  # noqa: E402
import run_rail as RR  # noqa: E402
from motionbench import charge, drive_lock  # noqa: E402
from motionbench.labsat import LabSat, clean  # noqa: E402
from cellbench.protocol import FIX_MODES  # noqa: E402

TEST = "SITE-ATTN"
SCENE, FROM_MIN = Q.STATIC, 300
APPROVED_BY = "총괄(사용자 위임 — 써 본 범위 저속 이동)"


def plan(positions: list[int], attn: list[int], check_attn: list[int]) -> list[tuple[int, list[int]]]:
    """[(자리, 감쇠 차례)]. 처음 자리는 check_attn 을 먼저 재고 나머지를 잰다 — 평평하면 거기서 멈추려고."""
    first = [d for d in check_attn if d in attn] + [d for d in attn if d not in check_attn]
    return [(p, first if i == 0 else list(attn)) for i, p in enumerate(positions)]


def window_median(samples: list[dict], t0: float, t1: float) -> tuple[float | None, int]:
    """구간 안 위치 잡은 실시간 표본의 셀별 C/N0 중앙 → 셀들의 중앙과 셀 수."""
    per: dict[str, list[float]] = {}
    for r in samples:
        if t0 <= r["t"] <= t1:
            for k, x in (r.get("cells") or {}).items():
                if isinstance(x, dict) and x.get("cn0") is not None and (x.get("age_s") if x.get("age_s") is not None else 99) < 10 \
                        and x.get("fix") in FIX_MODES:
                    per.setdefault(k, []).append(float(x["cn0"]))
    meds = [st.median(v) for v in per.values() if v]
    return (st.median(meds) if meds else None), len(meds)


def flat(windows: list[dict], pos: int, lo: int, hi: int, flat_db: float) -> tuple[bool, float | None]:
    """처음 자리에서 감쇠 lo 와 hi 의 C/N0 중앙 폭이 flat_db 아래면(또는 값이 없으면) 평평하다 — (평평한가, 폭)."""
    v = {w["attn_db"]: w["cn0_median"] for w in windows if w["pos_mm"] == pos}
    if v.get(lo) is None or v.get(hi) is None:
        return True, None
    gap = v[lo] - v[hi]
    return gap < flat_db, round(gap, 1)


def dock_cells(columns: list[list[int]], rows: list[int], skip: set[int]) -> list[int]:
    """독 배치의 rows 번째 줄(1부터)에 꽂은 셀 — 빼라고 한 셀(skip)과 셀 번호 없는 셀은 뺀다."""
    return [x for r in rows if 1 <= r <= len(columns) for x in columns[r - 1]
            if x and x not in skip and int(x) not in Q.cell_models.NO_SERIAL]


def live_ids(max_age: float = 10) -> list[int]:
    return sorted(int(k) for k, x in (Q.qc_now().get("cells") or {}).items()
                  if isinstance(x, dict) and x.get("age_s") is not None and x["age_s"] < max_age)


def not_fixed(expect: list[int]) -> list[int]:
    c = Q.qc_now().get("cells") or {}
    ok = {int(k) for k, x in c.items() if isinstance(x, dict) and x.get("age_s") is not None and x["age_s"] < 10 and x.get("fix") in FIX_MODES}
    return [s for s in expect if s not in ok]


def stop_tap(tap) -> None:
    """실시간 기록을 끈다 — venv 의 python.exe 는 진짜 파이썬을 자식으로 띄우므로 그 자식까지 끈다(11-27 B회차: 포트가 안 풀려 재부팅 실패)."""
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*live_tap.py*' } "
                    "| ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }"], capture_output=True)
    time.sleep(2)
    if tap is not None:
        Q.stop_tap(tap)


def rig_ok(run_min: float, say) -> str | None:
    """장비 상태를 명령으로 확인한다 — 문제면 이유 한 줄. 플러그 · 셀 · 레일은 건드리지 않는다."""
    ok, why = RR.drive_ok()
    if not ok:
        return f"드라이브 점검 실패 — {why}"
    try:
        r = clean(LabSat()._one("PLAY:?"))
    except Exception as e:
        return f"LabSat 응답 없음 ({e})"
    if "PLAY" not in r:
        return f"LabSat 응답 이상 — {r}"
    left = RR.marker_fresh_left()
    if left < run_min * 60 + 300:
        return f"입회 표지가 {left / 60:.0f}분 남음 — 걸리는 시간 약 {run_min:.0f}분 + 5분보다 짧다(tools/attend.py 로 현장 확인을 다시)"
    say(f"장비 확인 — 드라이브 {why} · LabSat {r} · 입회 표지 {left / 60:.0f}분 남음")
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="자리별 · 감쇠별 측정(시험 장소 확인)")
    ap.add_argument("--ref", required=True, help="기준 셀 R1 ~ R4 번호(쉼표) — 실시간 목록에 없으면 멈춘다")
    ap.add_argument("--positions", default="900,150,1650")
    ap.add_argument("--attn", default="0,6,12,18,24,31")
    ap.add_argument("--check-attn", default="0,18,31", help="처음 자리에서 먼저 잴 감쇠 — 첫 값과 끝 값의 폭으로 평평한지 본다")
    ap.add_argument("--flat-db", type=float, default=3.0)
    ap.add_argument("--settle", type=float, default=30, help="자리 옮긴 뒤 기다림(초)")
    ap.add_argument("--wait", type=float, default=20, help="감쇠 바꾼 뒤 기다림(초)")
    ap.add_argument("--hold", type=float, default=120, help="측정(초)")
    ap.add_argument("--park", type=int, help="끝나고 세워 둘 자리(mm)")
    ap.add_argument("--layout", default="Y", help="저장량 확인 세트 · 실시간 화면 배치 · 독 셀을 읽는 배치")
    ap.add_argument("--rows", default="1,3", help="독 셀을 꽂은 행(배치 파일 columns 의 몇 번째 줄) — 이 셀이 다 들어와야 시작")
    ap.add_argument("--skip", default="", help="독 배치에 있어도 기다리지 않을 셀(쉼표) — 시료 등, 실행 기록에 남긴다")
    ap.add_argument("--tag", default="")
    ap.add_argument("--no-red-gate", dest="red_gate", action="store_false")
    a = ap.parse_args(argv)
    refs = [int(x) for x in a.ref.split(",") if x.strip()]
    positions = [int(x) for x in a.positions.split(",") if x.strip()]
    attn = [int(x) for x in a.attn.split(",") if x.strip()]
    check = [int(x) for x in a.check_attn.split(",") if x.strip()]
    steps = plan(positions, attn, check)
    rows = [int(x) for x in a.rows.split(",") if x.strip()]
    skip = {int(x) for x in a.skip.split(",") if x.strip()}
    dock = dock_cells(Q.layout_columns(a.layout), rows, skip)
    run_min = (len(positions) * (a.settle + 60) + sum(len(s) for _, s in steps) * (a.wait + a.hold) + 900) / 60
    out = Q.record_dir(TEST, a.tag)
    log = out / "run.log"

    def say(m: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {m}"
        print(line, flush=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    summary: dict = {"test": TEST, "plan": steps, "refs": refs, "dock": dock, "rows": rows, "skip": sorted(skip), "flat_db": a.flat_db, "run_min": round(run_min), "scene": SCENE,
                     "from_min": FROM_MIN, "red_gate": a.red_gate}
    windows: list[dict] = []
    samples: list[dict] = []

    def save() -> None:
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        (out / "windows.json").write_text(json.dumps({"scene": SCENE, "from_min": FROM_MIN, "t_play": summary.get("t_play"),
                                                      "windows": windows}, ensure_ascii=False, indent=1), encoding="utf-8")

    say(f"── {TEST} · 자리 {positions} mm · 감쇠 {attn} dB · 단계 {a.wait:g}+{a.hold:g}초 · 약 {run_min:.0f}분 · 기준 셀 {refs}")
    if (why := rig_ok(run_min, say)):
        say(f"장비 확인 실패 — {why} — 아무것도 건드리지 않고 멈춘다")
        return 8
    held = drive_lock.take_round(f"{TEST} 자리별 감쇠")
    Q.TAP_LAYOUT = a.layout
    tap = ls = None
    stop = threading.Event()
    try:
        say(f"독 플러그 끔 → {charge.plug_set(False, say)}")
        summary["storage"] = Q.storage_ready(a.layout, say)
        save()
        tap = Q.start_tap("GNSS-STATIC", 3, out / "tap.log")
        time.sleep(25)
        expect = live_ids(30)
        stop_tap(tap)
        tap = None
        summary["expect"] = expect
        if (gone := [s for s in refs if s not in expect]):
            say(f"기준 셀 {gone} 의 실시간 데이터가 없다 — 장비를 움직이기 전에 멈춘다")
            return 5
        # 독 셀이 다 들어오는지(2026-12-01 QA 반려: 실시간 목록으로만 세면 가득 차 끊긴 독 셀이 빠진 채 기준 셀만으로 돈다)
        if (miss := [s for s in dock if s not in expect]):
            summary["dock_missing"] = miss
            say(f"독 셀 {miss} 의 실시간 데이터가 없다 — 장비를 움직이기 전에 멈춘다. 꺼졌거나 독 밖이거나 저장이 가득 찼다. "
                "가득 참이면 tools/qc_tests/full_cells_clear.py <주소> --targets <셀> 로 받고 비운 뒤 다시 띄운다")
            return 6
        Q.reboot(expect, say, expect=len(expect))          # 세트 밖 셀까지 저장량 · 돌아온 대수 확인 — 모자라면 여기서 멈춘다
        tap = Q.start_tap("GNSS-STATIC", run_min + 15, out / "tap.log")
        time.sleep(8)

        def sampler() -> None:
            with open(out / "samples.jsonl", "a", encoding="utf-8") as f:
                while not stop.is_set():
                    rec = {"t": time.time(), "cells": Q.qc_now().get("cells") or {}}
                    samples.append(rec)
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    stop.wait(2.0)
        threading.Thread(target=sampler, daemon=True).start()
        ls = LabSat()
        summary["t_play"] = ls.play(SCENE, FROM_MIN * 60)
        say(f"장면 {SCENE} {FROM_MIN}분부터 재생 · 감쇠 0 → {clean(ls._one('ATTN:00'))}")
        t0, again = time.time(), False
        while time.time() - t0 < 360 and not_fixed(expect):
            time.sleep(5)
            if not again and time.time() - t0 > 90:
                again = True
                if (bad := not_fixed(expect)):
                    say(f"90초 지나도 못 잡은 셀 {bad} — 다시 깨운다")
                    stop_tap(tap)
                    Q.reboot(bad, say, expect=None, storage_check=False)
                    tap = Q.start_tap("GNSS-STATIC", run_min + 15, out / "tap.log")
                    time.sleep(8)
        if (nf := not_fixed(expect)):
            say(f"6분 안에 위치를 못 잡은 셀 {nf} — 모터 전에 멈춘다")
            return 9
        say(f"정한 셀 {len(expect)}대 모두 위치 잡음 {time.time() - t0:.0f}초")
        save()
        if a.red_gate:
            t_gate = time.time()
            say(f"Red팀 통과 표지를 기다린다 — {out / 'RED_PASS'} (반려는 RED_VETO, 15분)")
            while not (out / "RED_PASS").exists():
                if (out / "RED_VETO").exists() or time.time() - t_gate > 900:
                    say("Red팀 반려 또는 15분 안에 통과 없음 — 모터를 움직이지 않고 멈춘다")
                    return 7
                time.sleep(5)
            say(f"Red팀 통과 표지 확인 ({time.time() - t_gate:.0f}초)")
        note = f"{TEST} 자리별 감쇠 — 레일 {positions} mm"
        for i, (mm, attns) in enumerate(steps):
            RR.wait_marker()
            rc, why = RR.goto_retry(mm, note, APPROVED_BY, out, say)
            if rc != 0:
                say(f"이동 실패({why}) — 측정을 멈춘다")
                return 2
            time.sleep(a.settle)
            for db in attns:
                say(f"{mm} mm · 감쇠 {db} dB → {clean(ls._one(f'ATTN:{db:02d}'))}")
                time.sleep(a.wait)
                w0 = time.time()
                time.sleep(a.hold)
                w1 = time.time()
                med, n = window_median(samples, w0, w1)
                windows.append({"label": f"{mm}mm_{db}dB", "pos_mm": mm, "attn_db": db, "t0": w0, "t1": w1, "cn0_median": med, "n_cells": n})
                save()
                say(f"{mm} mm · 감쇠 {db} dB 끝 · 셀 {n}대 C/N0 중앙 {med}")
                if i == 0 and len(check) >= 2 and db == check[-1]:
                    is_flat, gap = flat(windows, mm, check[0], check[-1], a.flat_db)
                    summary["flat_check"] = {"pos_mm": mm, "gap_db": gap, "flat": is_flat}
                    save()
                    if is_flat:
                        say(f"평평함 — {mm} mm 감쇠 {check[0]} 대 {check[-1]} dB 의 C/N0 중앙 폭 {gap} dB < {a.flat_db:g} — 멈춘다(포화가 안 풀림)")
                        return 4
        if a.park is not None:
            rc, why = RR.goto_retry(a.park, note + f" · 끝 자리 {a.park} mm", APPROVED_BY, out, say)
            summary["park"] = {"mm": a.park, "rc": rc, "why": why}
        return 0
    finally:
        stop.set()
        stop_tap(tap)
        if ls is not None:
            try:
                say(f"감쇠 0 → {clean(ls._one('ATTN:00'))} · LabSat 멈춤 → {ls.stop()}")
            except Exception as e:
                say(f"LabSat 되돌리기 실패 — {e}")
        say(f"독 플러그 켬 → {charge.plug_set(True, say)}")
        RR.MOTOR_RUNNING.unlink(missing_ok=True)
        held.release()
        save()
        say("끝")


if __name__ == "__main__":
    raise SystemExit(main())
