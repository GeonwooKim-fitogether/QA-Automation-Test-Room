"""출발 전 확인 자식 — 판정은 gps_source_check(f1557c1a) 그대로, live_raw 는 파일 꼬리에서 sec 구간만 읽는다 (R&D 2026-12-08, Red A 12-08 조건 1).

넣을 자리: cell-bench/tools/depart_check.py (gps_source_check.py 옆). 실행기(run_motion long)가 motionbench/depart.Check 로 낮은 우선순위
자식 프로세스로 띄운다. 사람이 직접 돌려도 된다. 읽기만 한다 — UDP 포트를 잡지 않고 장비 명령이 없다.

왜 따로인가: gps_source_check.live() 는 protocol_v4.read_raw 로 파일을 통째로 읽는다(read_bytes, 12-07 밤 880 MB). 여기서는 같은 판정
함수(gps_source_check.check)를 부르되, 그 안에서 쓰는 live() 만 꼬리 읽기(live_tail)로 바꿔 끼운다 — f1557c1a 파일은 고치지 않는다.

꼬리 읽기: 파일 끝에서 TAIL_START 바이트를 읽고, 맨 앞 레코드가 구간 시작(t1 − sec)보다 늦으면 두 배씩 TAIL_MAX 까지 넓힌다.
레코드는 '<QH'(수신 시각 µs · 길이) + 데이터그램이라 중간에서 읽기 시작하면 경계를 모른다 — 시각이 파일 시작 ~ t1 + 1시간 안이고
길이가 1 ~ N_MAX 이며 시각이 줄지 않는 레코드가 CHAIN 개 이어지는 첫 자리를 경계로 잡는다. 쓰다 끊긴 마지막 레코드는 버린다.
메모리 상한: Windows 작업 개체(Job)로 이 프로세스의 메모리를 MEM_MAX 로 묶는다. 넘으면 MemoryError 로 끝나고(끝 코드 1 이지만 '끝 코드'
줄이 없다) depart.parse 가 '확인 도구 오류'로 읽는다. 꼬리 읽기만으로도 쓰는 메모리는 TAIL_MAX 수준이다.

  (cell-bench\\tools 에서) ..\\..\\.venv\\Scripts\\python.exe -X utf8 depart_check.py --expect 23 [--skip 10686,10690] [--sec 60]
                          [--at "2026-12-08 21:40:00"] [--data <live_raw 폴더>]
출력: gps_source_check 와 같은 줄(첫 줄 '<시각> 끝 코드 N', 머리줄, 까닭줄, 셀마다 한 줄) 뒤에 '꼬리 읽기 …' 한 줄. 끝 코드도 같다(0 · 1 · 2).

장면 늦음(펌웨어 기준선 Red B 12-08 · 총괄 채택 scene_lag_fix_1208.md 0ac85aaf): --play-wall(재생 명령 PC 시각)과 --scene-start(장면 시작 UTC)를
주면, 같은 꼬리 읽기 패킷으로 '장면 늦음 <초> · 셀 <n> · 셀 중앙 <최소> ~ <최대>' 한 줄을 끝 코드 줄 · 셀 줄 뒤에 더 찍는다. 셀마다
(수신 PC 시각 − 셀 GPS 시각)의 중앙에서 (재생 명령 PC 시각 − 장면 시작 UTC)를 뺀 값이고, 그 셀들의 중앙이 늦음이다. PC 시계 어긋남은
두 항에 같이 들어가 빠진다. 실제 하늘 · 다른 재생 패킷은 |값| > LAG_SANE_S 라 빠진다. 위치를 못 잡은 셀 · --skip 셀은 넣지 않는다.
잴 셀이 없으면 '장면 늦음 못 잼 — …'. 판정(끝 코드)은 바꾸지 않는다 — 늦음을 받을지는 실행기(move_list)가 정한다.
"""
from __future__ import annotations

import argparse
import ctypes
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
for p in (str(HERE), str(BENCH)):
    if p not in sys.path:
        sys.path.insert(0, p)

REC = struct.Struct("<QH")       # protocol_v4.REC · live_tap 과 같다
TAIL_START = 8 << 20             # 처음 읽는 꼬리 8 MB — 60초는 약 3.4 MB(12-07 밤 시간당 약 200 MB)
TAIL_MAX = 64 << 20              # 꼬리 상한 64 MB — 넘으면 구간 앞이 모자란 채로 판정하고 그 사실을 줄에 남긴다
MEM_MAX = 768 << 20              # 이 프로세스 메모리 상한(작업 개체)
N_MAX = 4096                     # 데이터그램 길이 상한(셀 실시간 패킷은 수백 바이트)
CHAIN = 8                        # 경계로 받으려면 이어져야 하는 레코드 수
READ = {"files": 0, "bytes": 0, "short": []}   # 이 실행에서 읽은 양 — 마지막 줄과 시험이 본다
LAG_SANE_S = 30.0                # 장면 늦음으로 받는 셀 값 범위 ± — 실제 하늘(약 −56만 초) · 다른 재생 · 되풀이 장면(+122.6초씩)은 이 밖이라 빠지고, 남는 셀이 없으면 '못 잼'으로 멈춘다
LAG_MIN_PK = 5                   # 셀 하나의 늦음을 내려면 있어야 하는 위치 잡은 패킷 수(0.5초마다 → 60초면 약 120)
LAST = {"cells": None}           # 판정에 쓴 꼬리 읽기 패킷 — 장면 늦음이 같은 것을 다시 쓴다(두 번 읽지 않는다)


def cap_memory(limit: int = MEM_MAX) -> str:
    """이 프로세스를 메모리 상한이 있는 작업 개체에 넣는다. 못 넣어도 판정은 계속한다(꼬리 읽기가 1차 상한)."""
    if sys.platform != "win32":
        return "메모리 상한 없음(윈도 아님)"
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

    class Ext(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return f"메모리 상한 못 걺(작업 개체 {ctypes.get_last_error()})"
    info = Ext()
    info.Basic.LimitFlags = 0x100                    # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = limit
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # JobObjectExtendedLimitInformation
        return f"메모리 상한 못 걺(설정 {ctypes.get_last_error()})"
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        return f"메모리 상한 못 걺(넣기 {ctypes.get_last_error()})"
    return f"메모리 상한 {limit >> 20} MB"           # 작업 개체 손잡이는 프로세스가 끝날 때까지 둔다


def peak_mb() -> float | None:
    """이 프로세스가 쓴 가장 큰 메모리(MB) — 윈도만."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class Pmc(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    c = Pmc()
    c.cb = ctypes.sizeof(c)
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        return None
    return round(max(c.PeakWorkingSetSize, c.PeakPagefileUsage) / 2**20, 1)


def _chain_ok(b: bytes, i: int, lo: int, hi: int) -> bool:
    prev = lo
    for _ in range(CHAIN):
        if i + REC.size > len(b):
            return True                              # 끝에 닿음 — 거기까지 맞았으면 받는다
        t, n = REC.unpack_from(b, i)
        if not (prev <= t <= hi) or not (1 <= n <= N_MAX):
            return False
        prev = t
        i += REC.size + n
    return True


def parse(b: bytes, aligned: bool, lo_us: int, hi_us: int) -> list[tuple[float, bytes]]:
    """바이트 → [(수신 시각 초, 데이터그램)]. aligned 가 아니면 경계를 먼저 찾는다."""
    i = 0
    if not aligned:                                  # 경계는 레코드 하나 길이 안에 반드시 있다 — 그 너머는 찾지 않는다(깨진 파일에서 오래 돌지 않게)
        while i <= REC.size + N_MAX and i + REC.size <= len(b) and not _chain_ok(b, i, lo_us, hi_us):
            i += 1
        if i > REC.size + N_MAX:
            return []
    out = []
    while i + REC.size <= len(b):
        t, n = REC.unpack_from(b, i)
        i += REC.size
        if i + n > len(b):
            break
        out.append((t / 1e6, b[i:i + n]))
        i += n
    return out


def read_tail(path: Path, t0: float, t1: float, start: float) -> list[tuple[float, bytes]]:
    """파일 꼬리에서 t0 이후를 덮을 만큼만 읽는다 — 덮지 못한 채 TAIL_MAX 에 닿으면 READ['short'] 에 남긴다."""
    size = path.stat().st_size
    lo, hi = int((start - 60) * 1e6), int((t1 + 3600) * 1e6)
    want = TAIL_START
    while True:
        off = max(0, size - want)
        with open(path, "rb") as f:
            f.seek(off)
            b = f.read(size - off)
        recs = parse(b, off == 0, lo, hi)
        READ["bytes"] = READ["bytes"] + len(b)
        if off == 0 or (recs and recs[0][0] <= t0):
            return recs
        if want >= TAIL_MAX:
            READ["short"].append(path.name)
            return recs
        want *= 2


def live_tail(t0: float, t1: float, data: Path) -> dict[int, list]:
    """gps_source_check.live 와 같은 일 — 파일을 고르는 규칙도 같다. 읽기만 꼬리에서."""
    from cellbench.protocol import parse_gps
    out: dict[int, list] = {}
    for f in sorted(Path(data).glob("*.bin")):
        try:
            start = datetime.strptime(f.stem[:15], "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            continue
        if start > t1 or f.stat().st_mtime < t0:
            continue
        READ["files"] += 1
        for x, d in read_tail(f, t0, t1, start):
            if t0 <= x <= t1:
                g = parse_gps(d)
                if g:
                    out.setdefault(g.serial, []).append((x, g))
    LAST["cells"] = out
    return out


def scene_lag(cells: dict[int, list], play_wall: float, scene_start: float, skip: set[int] = frozenset()) -> dict:
    """셀마다 중앙((수신 시각 − 셀 GPS 시각) − (play_wall − scene_start)) → 그 셀들의 중앙 = 장면 늦음(초).
    재생 명령 앞에 받은 패킷(x < play_wall — 앞 재생 · 앞 운전)은 쓰지 않는다(Red A 12-08 B6).
    돌려주는 dict: lag_s · n(잰 셀) · lo · hi(셀 중앙 범위) · spread(hi − lo) — 잴 셀이 없으면 error."""
    import statistics as st
    from cellbench.protocol import FIX_MODES
    base = play_wall - scene_start
    per = {}
    for s, pk in cells.items():
        if s in skip:
            continue
        v = [(x - g.utc) - base for x, g in pk
             if x >= play_wall and g.utc and g.fix in FIX_MODES and (g.lat_deg, g.lon_deg) != (0.0, 0.0) and abs((x - g.utc) - base) <= LAG_SANE_S]
        if len(v) >= LAG_MIN_PK:
            per[s] = st.median(v)
    if not per:
        return {"error": f"장면으로 위치 잡은 셀 없음(셀 {len(cells)}대 · 재생 명령 {play_wall:.3f} · 장면 시작 {scene_start:.0f})"}
    m = sorted(per.values())
    return {"lag_s": round(st.median(m), 3), "n": len(m), "lo": round(m[0], 3), "hi": round(m[-1], 3), "spread": round(m[-1] - m[0], 3)}


def lag_line(r: dict) -> str:
    """depart.parse 가 읽는 한 줄."""
    if "error" in r:
        return f"장면 늦음 못 잼 — {r['error']}"
    return f"장면 늦음 {r['lag_s']:.3f}초 · 셀 {r['n']} · 셀 중앙 {r['lo']:.3f} ~ {r['hi']:.3f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", type=int, required=True, help="장면으로 위치를 잡아야 할 셀 수(뺀 셀 제외)")
    ap.add_argument("--sec", type=float, default=60.0)
    ap.add_argument("--at", help="지난 기록을 볼 때 끝 시각 'YYYY-MM-DD HH:MM:SS'(없으면 지금)")
    ap.add_argument("--skip", default="", help="뺄 셀 번호 쉼표 목록")
    ap.add_argument("--data", default=None, help="live_raw 폴더(없으면 gps_source_check.DATA)")
    ap.add_argument("--play-wall", type=float, default=None, help="장면 늦음 — 재생 명령을 보낸 PC 시각(epoch 초)")
    ap.add_argument("--scene-start", type=float, default=None, help="장면 늦음 — 장면 시작 UTC(epoch 초)")
    a = ap.parse_args(argv)
    cap = cap_memory()
    tc = time.perf_counter()
    import gps_source_check as G
    G.live = live_tail                               # 판정 함수는 그대로 — 읽기만 꼬리 읽기로
    t1 = datetime.strptime(a.at, "%Y-%m-%d %H:%M:%S").timestamp() if a.at else time.time()
    skip = {int(x) for x in a.skip.split(",") if x.strip()}
    rc, out = G.check(t1, a.sec, skip, a.expect, False, Path(a.data) if a.data else G.DATA)
    print(f"{datetime.now():%H:%M:%S} 끝 코드 {rc}")
    print("\n".join(out))
    if a.play_wall is not None and a.scene_start is not None:
        print(lag_line(scene_lag(LAST["cells"] or {}, a.play_wall, a.scene_start, skip)))
    print(f"꼬리 읽기 — 파일 {READ['files']}개 · {READ['bytes'] / 2**20:.1f} MB · {time.perf_counter() - tc:.2f}초 · 최대 메모리 {peak_mb()} MB · {cap}"
          + (f" · 꼬리 상한에 닿아 구간 앞이 모자람: {' · '.join(READ['short'])}" if READ["short"] else ""))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
