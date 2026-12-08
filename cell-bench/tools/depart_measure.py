"""출발 전 확인 실측 — 실제 크기 live_raw 로 걸린 시간 · 메모리 · 같은 PC 의 2 ms 고리 지연 p99 를 잰다 (R&D 2026-12-08, Red A 12-08 조건 1).

넣을 자리: cell-bench/tools/depart_measure.py. 레일이 서 있을 때(실행기가 돌지 않을 때)만 돌린다 — 잠금 data/motion.lock 을 쥘 수 없으면
시작하지 않는다. 장비 명령 없음 · UDP 포트를 잡지 않는다.

하는 일
  1. 이 프로세스 안에 2 ms 고리 스레드를 돌린다(실행기 주기 스레드 대역 — perf_counter 로 2 ms 마다 깨어 늦음을 잰다). setswitchinterval 0.5 ms ·
     우선순위 높임은 실행기와 같게(motionbench/rt.raise_process).
  2. 처음 BASE_S 초는 고리만 — 바탕 지연.
  3. 실행기와 똑같이 motionbench/depart.Check 로 확인 자식(tools/depart_check.py)을 띄우고 끝날 때까지 고리를 계속 잰다.
  4. 결과: 자식 걸린 시간 · 읽은 MB · 최대 메모리('꼬리 읽기' 줄) · 고리 늦음 p50 · p99 · 최대(바탕 / 확인 중) → data/depart_measure_<시각>.json
한계: 실제 EtherCAT 주기(서보 온)가 아니라 같은 PC 의 대역 고리다. 서보를 켠 정지 상태의 실제 주기 p99 는 실행기 기록(motion_long 의
주기 통계)으로 실험 세션이 따로 본다.

  (cell-bench 에서) ..\\.venv\\Scripts\\python.exe -X utf8 tools\\depart_measure.py --expect 23 --skip 10690 --at "2026-12-08 01:35:30"
    --at 은 880 MB 파일(20261207-213657.bin, 21:36:57 ~ 01:36)의 끝 무렵 — 실행기의 출발 전 확인은 늘 파일 끝(최근 --sec 초)을 보므로 그 자리를 잰다.
    파일 앞쪽 시각(예 21:41)을 주면 꼬리 읽기가 64 MB 상한에 닿아 '구간 앞이 모자람'으로 끝난다(12-08 실측 — 안전하게 실패하는 쪽).
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
import threading
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

PERIOD_S = 0.002
BASE_S = 10.0
LIMIT_S = 120.0


class Loop:
    """2 ms 마다 깨어 '계획 시각 − 실제 깬 시각' 늦음(ms)을 모은다."""

    def __init__(self):
        self.late: list[tuple[float, float]] = []
        self.stop = False

    def run(self) -> None:
        nxt = time.perf_counter() + PERIOD_S
        while not self.stop:
            while True:                              # 실행기처럼 바쁜 대기 + 짧은 쉼
                left = nxt - time.perf_counter()
                if left <= 0:
                    break
                if left > 0.001:
                    time.sleep(0.0005)
            now = time.perf_counter()
            self.late.append((now, (now - nxt) * 1000))
            nxt += PERIOD_S
            if now - nxt > 0.05:                     # 크게 밀리면 따라잡지 않고 다시 맞춘다(늦음은 이미 적혔다)
                nxt = now + PERIOD_S


def stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    return {"n": len(s), "p50_ms": round(st.median(s), 3), "p99_ms": round(s[min(len(s) - 1, int(len(s) * 0.99))], 3), "max_ms": round(s[-1], 3),
            "over_50ms": sum(1 for x in s if x > 50)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", type=int, required=True)
    ap.add_argument("--skip", default="")
    ap.add_argument("--sec", type=float, default=60.0)
    ap.add_argument("--at", default=None, help="지난 기록의 끝 시각 'YYYY-MM-DD HH:MM:SS' — 880 MB 파일이 쓰이던 때")
    ap.add_argument("--data", default=None)
    a = ap.parse_args(argv)
    from cellbench import proc
    from motionbench import depart, rt
    lock = proc.acquire_lock(BENCH / "data" / "motion.lock")
    if lock is None:
        print("실행기가 돌고 있다(motion.lock) — 레일이 서 있을 때만 잰다")
        return 1
    sys.setswitchinterval(0.0005)
    out = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "args": vars(a), "priority": rt.raise_process()}
    loop = Loop()
    th = threading.Thread(target=loop.run, daemon=True)
    th.start()
    time.sleep(BASE_S)
    t_base_end = time.perf_counter()
    skip = {int(x) for x in a.skip.split(",") if x.strip()}
    extra = [*(["--at", a.at] if a.at else []), *(["--data", a.data] if a.data else [])]
    orig = depart.command
    depart.command = lambda e, s, sec=60.0, py=None: orig(e, s, a.sec, py) + extra   # 실행기와 같은 Check 에 --at · --data 만 더한다
    c = depart.Check(a.expect, skip, a.sec)
    t0 = time.perf_counter()
    res = None
    while time.perf_counter() - t0 < LIMIT_S:
        res = c.poll()
        if res is not None:
            break
        time.sleep(0.05)
    t1 = time.perf_counter()
    c.stop()
    loop.stop = True
    th.join(2)
    out["child_s"] = round(t1 - t0, 2)
    out["child"] = {k: res.get(k) for k in ("code", "head", "why", "read", "error")} if res else {"error": f"{LIMIT_S:.0f}초 안에 안 끝남"}
    out["loop_base"] = stats([x for t, x in loop.late if t <= t_base_end])
    out["loop_during"] = stats([x for t, x in loop.late if t0 <= t <= t1])
    path = BENCH / "data" / f"depart_measure_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"기록 → {path}")
    lock.close()
    return 0 if res and res.get("code") is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
