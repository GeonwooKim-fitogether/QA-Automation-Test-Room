"""IMU-STATIC · IMU 정지 시험 판정 — 기록 폴더 summary.json 의 부팅마다 5분 기록 창에서 IMU 0.1초 값(0x0F 평균 기록 + 0x0E 를 0.1초로 평균 낸 값)으로
부팅마다 가속도 · 자이로 축마다 중앙값(칸)을 내어 생산 QC 프로그램과 같은 식으로 판정한다(기준 motionbench/criteria/qc_tests.json 의 IMU-STATIC 버전 0.3):
|acc_x| · |acc_y − 2048| · |acc_z| 가 100칸 미만, 자이로 세 축이 40칸 미만이면 그 부팅 통과, 한 부팅이라도 넘으면 불합격(식은 motionbench.qc_gate.imu_static_axes).
1칸은 가속도 0.488 mg(±16 g) · 자이로 0.07 °/s(±2000 dps). 중력 크기(g) · 자이로 영점 크기(°/s) · 정지 잡음(mg, 가속도 크기의 표준편차)은 살펴봄으로 함께 낸다.
같은 셀을 부팅 6번에 걸쳐 본다. 기록은 imu_static_run.py 가 쓴다(2026-11-12 전 기록 폴더 이름은 imuStill_<날짜>).
단계별 거르기: 실행기가 뺀 셀(앞 시험 불합격, summary.json 의 excluded)은 건너뛰고, 셀마다 합격 · 불합격을 data/qc_gate_<세트>.json 에 적는다.
--out <폴더> 를 주면 거르기 파일과 기록 폴더를 건드리지 않고, 부팅별 값(imu_items.json)과 셀별 판정(imu_static_verdict.json)을 그 폴더에만 쓴다(다시 판정 · 검토용).
사용: python -X utf8 imu_static_judge.py <기록 폴더 — 예 IMU-STATIC_20261112> [--extra <셀 기록 폴더>] [--out <폴더>]"""
import sys, json
from pathlib import Path
from datetime import datetime
import numpy as np
sys.stdout.reconfigure(encoding="utf-8")
import raw_layer as R
import gnss_static_judge as J
P = J.P
ARGS = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in ("--extra", "--out")]
if not ARGS:
    raise SystemExit(__doc__.splitlines()[-1])
D = J.DATA / ARGS[0]
EXTRA = [Path(sys.argv[sys.argv.index("--extra") + 1])] if "--extra" in sys.argv else []
OUT = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else None
from motionbench import qc_gate as G
CR = G.criteria("IMU-STATIC")
AMAX, GMAX = float(CR["acc_axis_max_lsb"]), float(CR["gyro_axis_max_lsb"])
j = json.load(open(D / "summary.json", encoding="utf-8"))
EX = J.excluded(j)
slot = {s: (c + 1, r + 1) for c, col in enumerate(j["columns"]) for r, s in enumerate(col)}
wins = []
for b in j["boots"]:
    t0 = datetime.strptime(b["from"], "%Y-%m-%d %H:%M:%S").timestamp(); t1 = datetime.strptime(b["to"], "%Y-%m-%d %H:%M:%S").timestamp()
    off = P.clock_offset(P.live(t0, t1)); wins.append((b["k"], t0, t1, off))
    print(f"부팅 {b['k']}: {b['from'][11:]}~{b['to'][11:]} · 셀 시계 차 {off:.1f}초", flush=True)
def tenth_avg(o, e, i0, i1):
    """판정 구간(파일 차례 i0 ~ i1)의 IMU 를 0.1초 값으로 모은다 — 0.1초 평균 기록(0x0F)은 그대로, 0.01초 기록(0x0E)은 한 메시지(10개 = 0.1초)를
    평균 내어 같은 0.1초 값으로 더한다. 셀 펌웨어는 이웃 표본 차이가 문턱을 넘으면 정지 중에도 0x0E 로 쓴다(2026-11-19 독 1행 1 · 4 · 5칸 —
    10686 은 부팅 6번 중 5번이 거의 0x0E 라 0x0F 만 쓰면 판정이 1번뿐이었다). (가속도, 각속도, 0x0E 에서 온 값 수)를 돌려준다."""
    acc, gyr, n_fast = [], [], 0
    if o is not None:
        sel = (o[1] >= i0) & (o[1] <= i1)
        acc.append(o[2][sel].astype(np.float64)); gyr.append(o[3][sel].astype(np.float64))
    if e is not None:
        sel = (e[1] >= i0) & (e[1] <= i1)
        if sel.any():
            _, inv = np.unique(e[1][sel], return_inverse=True)
            cnt = np.bincount(inv).astype(np.float64)[:, None]
            ea = np.zeros((cnt.shape[0], 3)); eg = np.zeros((cnt.shape[0], 3))
            np.add.at(ea, inv, e[2][sel].astype(np.float64)); np.add.at(eg, inv, e[3][sel].astype(np.float64))
            acc.append(ea / cnt); gyr.append(eg / cnt); n_fast = int(cnt.shape[0])
    if not acc:
        return np.zeros((0, 3)), np.zeros((0, 3)), 0
    return np.concatenate(acc), np.concatenate(gyr), n_fast


rows = []
for f in sorted(Path(j["ftg"]).glob("ftg_*.bin")) + [g for x in EXTRA for g in sorted(x.glob("ftg_*.bin"))]:
    s = int(f.name.split("_")[1])
    if s in EX:
        continue
    gps, e, o = R.read_file(f)
    if gps is None or (o is None and e is None):
        print(f"{s}: GPS 또는 IMU 없음"); continue
    t, gi = gps[0], gps[8]
    out = []
    for k, t0, t1, off in wins:
        m = (t >= t0 - off) & (t <= t1 - off); ii = gi[m]
        if len(ii) < 100:
            out.append(f"부팅{k} 기록 없음"); continue
        gaps = np.where(np.diff(ii) > 50)[0]
        if len(gaps): ii = ii[gaps[-1] + 1:]
        a, g, n_fast = tenth_avg(o, e, ii[0], ii[-1])
        if len(a) < 1000:
            out.append(f"부팅{k} IMU {len(a)}개"); continue
        mag = np.sqrt((a ** 2).sum(1)); gb = np.median(g, 0); am = np.median(a, 0)
        ax = G.imu_static_axes(am, gb, CR)
        row = {"boot": k, "cell": s, "slot": slot.get(s), "n": len(a), "n_fast": n_fast,
               "acc_dev_lsb": [round(v, 1) for v in ax["acc_dev_lsb"]], "gyro_lsb": [round(v, 1) for v in ax["gyro_lsb"]],
               "acc_dev_mg": [round(v / R.G_LSB * 1000, 1) for v in ax["acc_dev_lsb"]], "gyro_dps": [round(v / R.DPS_LSB, 2) for v in ax["gyro_lsb"]],
               "acc_bad": ax["acc_bad"], "gyro_bad": ax["gyro_bad"], "ok": ax["ok"],
               "g": float(np.median(mag)) / R.G_LSB, "acc_sd_mg": float(mag.std()) / R.G_LSB * 1000, "gb": float(np.sqrt((gb ** 2).sum())) / R.DPS_LSB,
               "gb_xyz": [round(float(v) / R.DPS_LSB, 2) for v in gb], "gyro_sd": float(g.std(0).mean()) / R.DPS_LSB}
        rows.append(row)
        out.append("가속도 " + "/".join(f"{v:+.0f}" for v in row["acc_dev_lsb"]) + " 자이로 " + "/".join(f"{v:+.0f}" for v in row["gyro_lsb"])
                   + ("" if ax["ok"] else " ←넘음"))
    print(f"{s} 칸 {slot.get(s)}: " + "  ".join(out), flush=True)
if OUT:
    OUT.mkdir(parents=True, exist_ok=True)
json.dump(rows, open((OUT or D) / "imu_items.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
mg, dps = 1000 / R.G_LSB, 1 / R.DPS_LSB
print(f"\n셀별 요약 (부팅 6번) — 축마다 중앙값의 크기 최대(칸, x · y−2048 · z) · 가속도 {AMAX:g}칸({AMAX * mg:.0f} mg) · 자이로 {GMAX:g}칸({GMAX * dps:.1f} °/s) 미만이면 통과"
      " · 살펴봄: 중력 g · 자이로 영점 °/s · 정지 잡음 mg")
by = {}
for r in rows: by.setdefault(r["cell"], []).append(r)
GP = G.path(j["layout"].split("-")[0], J.DATA); GATE = None if OUT else G.load(GP)
verdict = {"criteria": f"IMU-STATIC {CR['version']}", "source": D.name, "cells": {}}
for s, lst in sorted(by.items()):
    amax = [max(abs(r["acc_dev_lsb"][i]) for r in lst) for i in range(3)]; gmax = [max(abs(r["gyro_lsb"][i]) for r in lst) for i in range(3)]
    bad = [r["boot"] for r in lst if not r["ok"]]
    g = [r["g"] for r in lst]; b = [r["gb"] for r in lst]; n = [r["acc_sd_mg"] for r in lst]
    axes = lambda v, u: " · ".join(f"{a} {x:.0f}({x * u:.1f})" for a, x in zip("xyz", v))
    print(f"  {s}: n={len(lst)} 가속도 {axes(amax, mg)} · 자이로 {axes(gmax, dps)} · 넘은 부팅 {len(bad)}/{len(lst)}"
          f" · 살펴봄 중력 {min(g):.4f}~{max(g):.4f} · 영점 {min(b):.2f}~{max(b):.2f} · 잡음 {min(n):.1f}~{max(n):.1f} mg" + ("  ← 불합격" if bad else ""))
    why = (f"축마다 최대 — 가속도 x {amax[0]:.0f} · y−2048 {amax[1]:.0f} · z {amax[2]:.0f}칸(기준 {AMAX:g}) · 자이로 x {gmax[0]:.0f} · y {gmax[1]:.0f} · z {gmax[2]:.0f}칸(기준 {GMAX:g})"
           f" — 넘은 부팅 {len(bad)}/{len(lst)}")
    verdict["cells"][str(s)] = {"status": G.FAIL if bad else G.PASS, "boots": len(lst), "bad_boots": bad, "acc_max_lsb": [round(v, 1) for v in amax],
                                "gyro_max_lsb": [round(v, 1) for v in gmax], "acc_max_mg": [round(v * mg, 1) for v in amax], "gyro_max_dps": [round(v * dps, 2) for v in gmax],
                                "g_min": round(min(g), 4), "g_max": round(max(g), 4), "gb_max_dps": round(max(b), 2), "acc_sd_mg_max": round(max(n), 2), "why": why}
    if GATE is not None:
        G.record(GATE, s, "IMU-STATIC", G.FAIL if bad else G.PASS, D.name, why)
npass = sum(1 for v in verdict["cells"].values() if v["status"] == G.PASS)
if GATE is not None:
    G.save(GP, GATE)
    print(f"단계별 거르기 — IMU-STATIC 합격 {npass} · 불합격 {len(by) - npass} → {GP.name}")
else:
    json.dump(verdict, open(OUT / "imu_static_verdict.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"다시 판정 — IMU-STATIC 합격 {npass} · 불합격 {len(by) - npass} → {OUT / 'imu_static_verdict.json'} (거르기 파일은 건드리지 않음)")
