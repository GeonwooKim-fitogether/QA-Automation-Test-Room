"""셀 실시간 화면 — 라이브 허브로 들어오는 모든 셀의 C/N0 · 위성 수 · 위치를 1초마다 본다(포트 8770).

화면 값은 판정값이 아니라 탐색값이다(화면 위에 '탐색값 · QA 전'). 셀을 옮기면 몇 초 안에 값이 바뀐다.

포트를 잡지 않는다: 실시간 기록기(회차 실행기 · live_tap.py · RF 탐색 실행기)가 쓰는 data/live_raw/<시각>.bin 을
뒤따라 읽기만 한다. UDP 60222 는 한 프로그램만 잡을 수 있어, 이 화면이 잡으면 실행기가 뜨지 못한다.
- 기록기가 하나도 안 돌면 화면 위에 '기록기 꺼짐'이 뜬다.
- RF 탐색 실행기가 LabSat 되감기 · 셀 재부팅 · 위치 잡기 중이면 그 시작 시각과 경과 분을 띄운다(run.log 를 읽는다).
- 원본 파일이 지워지거나 깨져도 읽기 줄기가 멈추지 않는다 — 다음 파일이 생기면 그쪽으로 옮긴다.

쓰기(장비 venv, cell-bench 폴더에서):  python -X utf8 tools/cell_live_view.py [--port 8770] [--seats 자리표.json]
열기: http://127.0.0.1:8770
꺼져도 다시 띄우기 · 로그온 때 저절로 띄우기: tools/cell_live_view_keep.ps1 (README 는 그 파일 머리)

자리: --seats 의 JSON({"10679": "1행 6칸", ...})을 10초마다 다시 읽는다. 실험 세션이 셀을 옮기면 이 파일만 고치면 된다.
파일이 없으면 --layout 이름(motionbench/dock_layout.json)으로 'N행 M칸'을 만든다. 둘 다 없으면 '자리 미확인'.
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics as st
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cellbench import protocol as P  # noqa: E402
from motionbench.live_tap import REC  # noqa: E402

REFS = {10686: "R1", 11620: "R2", 10683: "R3", 10684: "R4",
        10695: "R5", 10696: "R6", 10697: "R7", 10698: "R8"}   # R5 ~ R8: 사용자 12-02 사진(뒷면 번호 · 스티커)
PINNED = ["R5", "R6", "R7", "R8"]                               # 사용자 12-02 "R5~R8만 그대로 놔줘" — 맨 앞 고정
KEEP = 300.0          # 셀마다 지난 5분을 들고 있는다(작은 그래프)
STALE = 5.0           # 이 초보다 오래 안 들어온 셀 · 원본은 '끊김'


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Cells:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.hist: dict[int, collections.deque] = {}
        self.last: dict[int, dict] = {}
        self.file = ""
        self.file_t = 0.0   # 원본이 마지막으로 늘어난 벽시계 시각
        self.read_err = ""  # 읽기 줄기가 마지막으로 만난 오류(화면에 한 줄)
        # 사용자 12-02 "first time to fix 값도 중요할 것 같아": 실행기의 마지막 '원격 재부팅 … 측정 복귀' 시각부터 셀마다 첫 위치까지 초
        self.ref_t: float | None = None
        self.first: dict[int, float] = {}
        self.unfixed: set[int] = set()

    def set_ref(self, t: float | None) -> None:
        with self.lock:
            if t != self.ref_t:
                self.ref_t, self.first, self.unfixed = t, {}, set()

    def add(self, t: float, d: bytes) -> None:
        lv = P.parse_live(d)
        if not lv:
            return
        g = P.parse_gps(d)
        fixed = bool(g and g.fix in ("A", "D", "F", "R") and ((g.lat_deg or 0) != 0 or (g.lon_deg or 0) != 0))
        row = {"t": t, "bat": lv.battery, "fix": g.fix if g else None, "fixed": fixed,
               "cn0": g.cn0 if g else None, "sats": g.sats if g else None}
        with self.lock:
            h = self.hist.setdefault(lv.serial, collections.deque())
            h.append((t, row["cn0"] if fixed else None, row["sats"] if g else None, fixed))
            while h and h[0][0] < t - KEEP:
                h.popleft()
            self.last[lv.serial] = row
            if self.ref_t is not None and t >= self.ref_t and lv.serial not in self.first:
                if not fixed:
                    self.unfixed.add(lv.serial)                 # 재부팅 뒤 위치 없음을 본 셀만 첫 위치 시각을 믿는다
                elif lv.serial in self.unfixed:
                    self.first[lv.serial] = t - self.ref_t
                else:
                    self.first[lv.serial] = -1                  # 보기 시작했을 때 이미 위치를 잡고 있었음 → 모름

    def snapshot(self, now: float | None = None, seats: dict[int, str] | None = None) -> dict:
        now = time.time() if now is None else now
        seats = seats or {}
        out = []
        with self.lock:
            for s, r in self.last.items():
                h = self.hist.get(s, ())
                c10 = [c for (t, c, _, f) in h if f and c is not None and t >= now - 10]     # 10초 · 60초 중앙(위치 잡은 패킷만)
                c60 = [c for (t, c, _, f) in h if f and c is not None and t >= now - 60]
                f60 = [f for (t, _, _, f) in h if t >= now - 60]
                spark = []
                for k in range(60):   # 5분을 5초 칸 60개로
                    a, b = now - KEEP + k * 5, now - KEEP + (k + 1) * 5
                    v = [c for (t, c, _, f) in h if a <= t < b and f and c is not None]
                    spark.append(st.median(v) if v else None)
                out.append({"serial": s, "name": REFS.get(s, ""), "seat": seats.get(s), "age": round(now - r["t"], 1),
                            "bat": r["bat"], "fix": r["fix"], "fixed": r["fixed"],
                            "cn0": r["cn0"] if r["fixed"] else None, "sats": r["sats"],
                            "cn0_10": st.median(c10) if c10 else None,
                            "cn0_60": st.median(c60) if c60 else None,
                            "fix60": round(100 * sum(f60) / len(f60)) if f60 else None,
                            "spark": spark,
                            "ttff": round(self.first[s]) if s in self.first else None,
                            "ttff_wait": (round(now - self.ref_t) if self.ref_t and s not in self.first else None),
                            "ref": time.strftime("%H:%M:%S", time.localtime(self.ref_t)) if self.ref_t else None})
            for s, nm in REFS.items():                 # 기준 셀은 한 번도 안 들어와도 카드를 둔다(끊긴 것이 보이게)
                if s not in self.last:
                    out.append({"serial": s, "name": nm, "seat": seats.get(s), "age": None, "bat": None, "fix": None,
                                "fixed": False, "cn0": None, "sats": None, "cn0_10": None, "cn0_60": None, "fix60": None,
                                "spark": [None] * 60, "ttff": None, "ttff_wait": None, "ref": None})
            src, src_age, err = self.file, (round(now - self.file_t, 1) if self.file_t else None), self.read_err

        # 사용자 12-02 "안좋은 순으로 차순정리해줘": 위치 없음 → C/N0(10초 중앙) 낮은 순 · 5초 넘게 안 들어온 셀은 맨 뒤.
        # R5 ~ R8 은 맨 앞 고정(사용자 12-02), 나머지만 안 좋은 순
        def bad(x):
            if x["name"] in PINNED:
                return (0, PINNED.index(x["name"]), 0, 0, 0)
            v = x["cn0_10"] if x["cn0_10"] is not None else x["cn0"]
            old = x["age"] is None or x["age"] > STALE
            return (1, old, v is not None, v if v is not None else 0, x["serial"])
        out.sort(key=bad)
        return {"now": time.strftime("%H:%M:%S", time.localtime(now)), "file": src, "file_age": src_age,
                "read_err": err, "cells": out}


# ---- RF 탐색 실행기의 run.log — 되감기 · 재부팅 · 위치 잡기 중인지 ----
_alive = {"t": 0.0, "v": False}


def _runner_alive() -> bool:
    """RF 탐색 실행기 프로세스가 살아 있나(10초마다 한 번 확인) — 멈춘 실행기의 옛 로그로 띠를 띄우지 않게."""
    if time.time() - _alive["t"] > 10:
        import subprocess
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "Get-CimInstance Win32_Process | Where-Object Name -eq 'python.exe' | ForEach-Object CommandLine"],
                                 capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace").stdout
        except Exception:
            out = ""
        _alive.update(t=time.time(), v="rf_explore_start" in (out or ""))
    return _alive["v"]


def _last_log(root: Path) -> Path | None:
    logs = sorted(root.glob("data/RF_EXPLORE_*/run.log"), key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


def phase_of(lines: list[str]) -> dict | None:
    """run.log 끝 줄들 → {'state': 'acquire'|'end', 'since': 'HH:MM:SS'} 또는 None(기록 중)."""
    t_play = t_rec = None
    for ln in lines:
        if "분부터 재생" in ln:
            t_play = ln[:8]
        if "감쇠 18 dB" in ln or "기록 중" in ln:
            t_rec = ln[:8]
        if "정한 시간 끝" in ln:
            return {"state": "end", "since": ln[:8]}
    if t_play and (t_rec is None or t_rec < t_play):
        return {"state": "acquire", "since": t_play}
    return None


def phase(root: Path) -> dict | None:
    try:
        lg = _last_log(root)
        if not lg or time.time() - lg.stat().st_mtime > 900 or not _runner_alive():
            return None
        return phase_of(lg.read_text(encoding="utf-8", errors="replace").splitlines()[-40:])
    except OSError:
        return None


def ref_of(lines: list[str], now: float | None = None) -> float | None:
    """마지막 재생 뒤 첫 '원격 재부팅 … 측정 복귀' 줄의 시각(벽시계 초)."""
    hit = None
    for ln in lines:
        if "분부터 재생" in ln:
            hit = "play"
        elif hit == "play" and "원격 재부팅" in ln and "측정 복귀" in ln:
            hit = ln[:8]
    if not hit or hit == "play":
        return None
    now = time.time() if now is None else now
    h, m, s = (int(x) for x in hit.split(":"))
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, s, 0, 0, -1))
    return t - 86400 if t > now + 60 else t


def ref_epoch(root: Path) -> float | None:
    try:
        lg = _last_log(root)
        return ref_of(lg.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]) if lg else None
    except (OSError, ValueError):
        return None


# ---- 자리 ----
def seats_from(seats_file: Path | None, layout: str | None, layout_file: Path) -> tuple[dict[int, str], str]:
    """자리표 → ({셀: 'N행 M칸'}, 출처 글). 자리표 파일이 먼저, 없으면 배치 이름."""
    try:
        if seats_file and seats_file.exists():
            d = json.loads(seats_file.read_text(encoding="utf-8"))
            return {int(k): str(v) for k, v in d.items() if not str(k).startswith("_")}, f"자리표 {seats_file.name}"
        if layout:
            cols = json.loads(layout_file.read_text(encoding="utf-8"))[layout]["columns"]
            return ({int(s): f"{ri + 1}행 {k + 1}칸" for ri, col in enumerate(cols) for k, s in enumerate(col) if s},
                    f"배치 {layout}")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}, "자리 미확인"


# ---- 원본 뒤따라 읽기 ----
def _resync(b: bytes, now_us: float | None = None) -> int:
    """파일 중간부터 읽을 때 레코드 머리를 찾는다. 못 찾으면 0."""
    i = _find(b, now_us)
    return 0 if i is None else i


def _find(b: bytes, now_us: float | None = None) -> int | None:
    """레코드 머리 자리(시각이 그럴듯하고 길이가 라이브 메시지 길이, 다음 머리도 그럴듯함). 없으면 None."""
    now = time.time() * 1e6 if now_us is None else now_us
    for i in range(0, min(len(b), 200_000)):
        if i + REC.size > len(b):
            break
        t, n = REC.unpack_from(b, i)
        if abs(t - now) < 86400e6 and 0 < n <= 4096:
            j = i + REC.size + n
            if j <= len(b) and b[i + REC.size:i + REC.size + 4] == b"FITO":
                return i                               # 내용이 라이브 메시지 머리('FITO')로 시작 — 확실한 기록
            if j + REC.size <= len(b):
                t2, n2 = REC.unpack_from(b, j)
                if abs(t2 - t) < 10e6 and 0 < n2 <= 4096:
                    return i
    return None


class Follower:
    """가장 새 live_raw 파일을 뒤따라 읽는다. 더 새 파일이 생기면 그쪽으로 옮긴다.
    step() 하나가 한 번 돌기 — 어떤 오류가 나도 줄기는 살아 있고, 열린 파일을 닫고 다음 step 에서 다시 연다."""

    BACKFILL = 14_000_000   # 새 파일로 옮길 때 지난 약 5분(16대 · 0.5초마다)만 다시 채운다

    def __init__(self, cells: Cells, raw: Path, root: Path) -> None:
        self.cells, self.raw, self.root = cells, raw, root
        self.cur: Path | None = None
        self.fh = None
        self.buf = b""
        self.next_ref = 0.0
        self.started = False

    def _feed(self, buf: bytes, resync: bool = False) -> bytes:
        """기록 묶음을 셀에 넣고, 끝에 덜 들어온 조각을 돌려준다. 깨진 머리는 다음 그럴듯한 머리로 건너뛴다."""
        i = _resync(buf) if resync else 0
        while i + REC.size <= len(buf):
            t, n = REC.unpack_from(buf, i)
            if n == 0 or n > 4096:                     # 깨진 머리(없으면 다음 조각을 기다림)
                j = _find(buf[i + 1:])
                if j is None:
                    i = max(i, len(buf) - 200_000)
                    break
                i += 1 + j
                continue
            if i + REC.size + n > len(buf):
                break
            self.cells.add(t / 1e6, buf[i + REC.size:i + REC.size + n])
            i += REC.size + n
        return buf[i:]

    def _close(self) -> None:
        try:
            if self.fh:
                self.fh.close()
        except OSError:
            pass
        self.cur, self.fh, self.buf = None, None, b""

    def step(self) -> None:
        try:
            if time.time() >= self.next_ref:
                self.cells.set_ref(ref_epoch(self.root))
                self.next_ref = time.time() + 5
            files = sorted(self.raw.glob("*.bin"))
            newest = files[-1] if files else None
            if newest is not None and self.cur is None and not self.started:
                self.started = True                    # 처음 켤 때: 지난 5분 안에 쓰인 앞 파일들도 채운다(되감기마다 파일이 바뀜)
                for f in files[:-1]:
                    if f.stat().st_mtime >= time.time() - KEEP:
                        with open(f, "rb") as fh:
                            fh.seek(max(0, f.stat().st_size - self.BACKFILL))
                            self._feed(fh.read(), resync=True)
            if newest is not None and newest != self.cur:
                self._close()
                fh = open(newest, "rb")
                size = newest.stat().st_size
                fh.seek(max(0, size - self.BACKFILL))
                buf = fh.read()
                self.cur, self.fh, self.buf = newest, fh, buf[_resync(buf):]
                with self.cells.lock:
                    self.cells.file = newest.name
            elif newest is None and self.cur is not None:
                self._close()
            if self.fh:
                chunk = self.fh.read()
                if chunk:
                    self.buf += chunk
                    with self.cells.lock:
                        self.cells.file_t = time.time()
                self.buf = self._feed(self.buf)
            with self.cells.lock:
                self.cells.read_err = ""
        except Exception as e:                         # noqa: BLE001 — 화면은 무엇이 나도 살아 있어야 한다
            with self.cells.lock:
                self.cells.read_err = f"{type(e).__name__}: {e}"[:160]
            log("읽기 오류 — 파일을 닫고 다시 연다: " + self.cells.read_err)
            self._close()

    def run(self, stop: threading.Event | None = None, tick: float = 0.5) -> None:
        stop = stop or threading.Event()
        while not stop.is_set():
            self.step()
            stop.wait(tick)


PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>셀 실시간</title><style>
:root{--bg:#fafaf8;--fg:#1f1f1d;--mut:#6b6a65;--line:#e3e1da;--g:#3b6d11;--gs:#eaf3de;--a:#854f0b;--as:#faeeda;--r:#a32d2d;--rs:#fcebeb;--n:#5f5e5a;--ns:#f1efe8;--i:#185fa5;--is:#e6f1fb}
@media (prefers-color-scheme:dark){:root{--bg:#1c1c1a;--fg:#ecebe6;--mut:#a3a19a;--line:#3a3935;--g:#c0dd97;--gs:#27500a;--a:#fac775;--as:#633806;--r:#f7c1c1;--rs:#791f1f;--n:#d3d1c7;--ns:#444441;--i:#b5d4f4;--is:#0c447c}}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font-family:system-ui,"Malgun Gothic",sans-serif}
h1{font-size:18px;font-weight:500;margin:0 0 4px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.tag{font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px;background:var(--is);color:var(--i)}
.sub{color:var(--mut);font-size:13px;margin-bottom:12px}
.warn{background:var(--rs);color:var(--r);padding:8px 12px;border-radius:8px;margin-bottom:12px;font-size:14px}
.warn.re{background:var(--is);color:var(--i)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}
.c{border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.c.g{background:var(--gs);color:var(--g)}.c.a{background:var(--as);color:var(--a)}.c.r{background:var(--rs);color:var(--r)}.c.n{background:var(--ns);color:var(--n)}
.top{display:flex;justify-content:space-between;font-size:13px;gap:6px}.id{font-weight:600}
.seat{font-size:12px;opacity:.85}
.big{font-size:30px;font-weight:500;line-height:1.2;margin:4px 0}.big small{font-size:14px;font-weight:400}
.row{font-size:13px;display:flex;justify-content:space-between}svg{width:100%;height:34px;margin-top:6px}
.leg{font-size:12px;color:var(--mut);margin-top:12px}
</style></head><body>
<h1>셀 실시간 <span class="tag">탐색값 · QA 전</span></h1><div class="sub" id="sub">-</div><div id="warn"></div><div class="grid" id="grid"></div>
<div class="leg">색: 35 초과 초록 · 30 초과 ~ 35 노랑 · 30 이하 빨강 · 위치 없음 회색 · 큰 숫자 = 지금 C/N0(dB-Hz) · 작은 그래프 = 지난 5분(5초 중앙) · 기준 셀 R1 ~ R4</div>
<script>
const $=id=>document.getElementById(id);
function cls(v){if(v==null)return'n';if(v>35)return'g';if(v>30)return'a';return'r'}
function spark(a){const W=180,H=34,lo=20,hi=50;let p='',on=false;a.forEach((v,i)=>{const x=i*W/(a.length-1);if(v==null){on=false;return}
const y=H-(Math.max(lo,Math.min(hi,v))-lo)/(hi-lo)*H;p+=(on?'L':'M')+x.toFixed(1)+' '+y.toFixed(1);on=true});
const y35=H-(35-lo)/(hi-lo)*H;return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><line x1="0" x2="${W}" y1="${y35}" y2="${y35}" stroke="currentColor" stroke-opacity=".25" stroke-dasharray="3 3"/><path d="${p}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`}
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let fails=0;
async function tick(){let d;try{d=await (await fetch('/data',{cache:'no-store'})).json();fails=0;}
catch(e){if(++fails>=3)$('warn').innerHTML='<div class="warn">화면 서버 응답 없음 - 다시 뜨기를 기다리는 중(cell_live_view_keep 이 다시 띄웁니다)</div>';return;}
$('sub').textContent=`${d.now} · 셀 ${d.cells.length}대 · 원본 ${d.file||'없음'} · 자리 ${d.seat_src||'자리 미확인'}`;
const ph=d.phase;let pw='';if(ph&&ph.state==='acquire'){const [h,m,s]=ph.since.split(':').map(Number);const now=new Date();const st=new Date(now);st.setHours(h,m,s);const mins=Math.max(0,Math.round((now-st)/60000));
pw=`<div class="warn re">재부팅 중 · 값 쓰지 않음 - LabSat 되감기 · 셀 재부팅 · 위치 잡는 중 · ${ph.since} 부터 약 ${mins}분째 (보통 2 ~ 3분, 길면 12분). 끝나면 값이 다시 들어옵니다</div>`}
else if(ph&&ph.state==='end'){pw=`<div class="warn">정한 기록 시간이 끝났습니다(${ph.since}) - 다시 켜려면 실험 세션에 말해 주세요</div>`}
if(!pw&&(d.file_age==null||d.file_age>5))pw=`<div class="warn">기록기 꺼짐 - 원본이 ${d.file_age==null?'없음':d.file_age+'초째 안 늘어남'} · live_tap.py 를 켜야 값이 움직입니다</div>`;
if(d.read_err)pw+=`<div class="warn">원본 읽기 오류 - ${esc(d.read_err)} · 다시 여는 중</div>`;
$('warn').innerHTML=pw;
const ago=a=>a==null?'안 들어옴':a<120?Math.round(a)+'초 전':a<7200?Math.round(a/60)+'분 전':Math.round(a/3600)+'시간 전';
$('grid').innerHTML=d.cells.map(c=>{const old=c.age==null||c.age>5,k=old?'n':cls(c.cn0);
return `<div class="c ${k}"><div class="top"><span class="id">${c.name?c.name+' · ':''}${c.serial}</span><span>${old?ago(c.age):'배터리 '+c.bat+' %'}</span></div>
<div class="seat">${c.seat?esc(c.seat):'자리 미확인'}</div>
<div class="big">${old?'-':(c.cn0??'-')} <small>위성 ${old?'-':(c.sats??'-')}</small></div>
<div class="row"><span>10초 ${c.cn0_10??'-'} · 60초 ${c.cn0_60??'-'}</span><span>위치 ${c.fix60??'-'} %</span></div>
<div class="row"><span>첫 위치 ${c.ttff!=null?(c.ttff<0?'모름(다음 재부팅부터)':c.ttff+'초'):(c.ttff_wait!=null?'아직 ('+c.ttff_wait+'초째)':'-')}</span><span>${c.ref?'재부팅 '+c.ref:''}</span></div>${spark(c.spark)}</div>`}).join('')}
tick();setInterval(tick,1000);
</script></body></html>"""


def make_handler(cells: Cells, root: Path, seats_file: Path | None, layout: str | None):
    layout_file = root / "motionbench" / "dock_layout.json"
    cache = {"t": 0.0, "v": ({}, "자리 미확인")}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            try:
                if self.path.startswith("/data"):
                    if time.time() - cache["t"] > 10:
                        cache.update(t=time.time(), v=seats_from(seats_file, layout, layout_file))
                    seats, src = cache["v"]
                    snap = cells.snapshot(seats=seats)
                    snap.update(seat_src=src, phase=phase(root))
                    body, ct, code = json.dumps(snap, ensure_ascii=False).encode(), "application/json; charset=utf-8", 200
                else:
                    body, ct, code = PAGE.encode(), "text/html; charset=utf-8", 200
            except Exception as e:                     # noqa: BLE001 — 요청 하나의 오류로 서버가 죽지 않게
                log("요청 오류: " + "".join(traceback.format_exception_only(type(e), e)).strip())
                body, ct, code = json.dumps({"error": str(e)}, ensure_ascii=False).encode(), "application/json; charset=utf-8", 500
            try:
                self.send_response(code)
                self.send_header("Content-Type", ct)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass                                   # 브라우저가 먼저 끊음

        def log_message(self, *_):
            pass
    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--root", type=Path, default=ROOT, help="cell-bench 폴더(data/live_raw 를 읽는 곳)")
    ap.add_argument("--seats", type=Path, default=None, help="자리표 JSON {셀: 'N행 M칸'} (기본: <root>/data/live_view_seats.json)")
    ap.add_argument("--layout", default=None, help="자리표가 없을 때 쓸 배치 이름(motionbench/dock_layout.json)")
    a = ap.parse_args()
    seats_file = a.seats or a.root / "data" / "live_view_seats.json"
    cells = Cells()
    fol = Follower(cells, a.root / "data" / "live_raw", a.root)
    threading.Thread(target=fol.run, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(cells, a.root, seats_file, a.layout))
    log(f"셀 실시간 → http://{a.host}:{a.port}  (원본 {fol.raw} · 자리표 {seats_file})")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
