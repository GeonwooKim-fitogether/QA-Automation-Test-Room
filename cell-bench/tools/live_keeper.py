"""늘 켜진 기록기 — 회차가 없을 때 셀 라이브(UDP 60222)를 쥐고, 모든 셀의 실시간 요약을 watch_now.json 에 5초마다 쓴다.

qc_now.json 에는 쓰지 않는다 — 실행기(셀 세기 · 위치 잡기 기다림) · 충전 유지(시험 중 판단) · 백업(시험 중이면 건너뜀)이 그 파일을
'시험 중'으로 읽기 때문이다(Red 12-03). watch_now.json 은 결과판 서버만 읽는다: qc_now.json 이 없거나 시험 없음(idle)일 때
그 대신 watch_now.json 을 클라우드 표 rail_now 에 올리고(cellbench/rail_cloud.py), /api/qc_now 도 같이 돌려준다(serve_board.py).
그래서 이 기록기가 쓰는 5초가 클라우드 결과판 '레일 시험 > 실시간'의 회차 밖 갱신 간격이다.
회차 중에는 실행기의 live_tap 이 qc_now.json 을 1초마다 쓰고 결과판이 2초마다 올린다.

포트 넘기기 — 실행기(qc_round · RF 탐색 · GNSS-정지)는 시작할 때 수집 실행기 잠금(data/qc_loop.lock)을 먼저 쥔다.
- 이 기록기는 0.2초마다 그 잠금 파일의 첫 바이트를 '읽기만' 한다. Windows 에서 잠긴 바이트는 읽기가 PermissionError 로 실패한다.
  잠금을 쥐었다 놓는 방식은 실행기와 같은 순간에 겹치면 실행기가 '잠금을 다른 프로그램이 쥐고 있다'로 멈추므로 쓰지 않는다.
- 잠금이 두 번 이어 보이면(0.2초 간격 — 충전 유지가 틱마다 잠깐 쥐었다 놓는 것은 넘긴다) 포트를 놓고 watch_now.json 을 지운다.
  풀리면 다시 쥔다.
- 잠금 없이 포트를 여는 실행기(run_common 의 storage_ready · rail_cells · attn_sweep 등)는 cellbench/cells.py 의 bind_live_udp 가
  막히는 순간 '포트를 달라'는 표지(PORT_REQUEST)를 남기고 15초까지 다시 시도한다. 기록기는 0.2초마다 표지를 보고, 새 표지면
  바로 포트를 놓은 뒤 YIELD_S(60초) 동안 다시 쥐지 않는다 — 실행기가 포트를 열고 닫기를 되풀이해도 그 사이에 끼지 않게.
- 표지 없이 포트를 쥔 다른 프로그램이 있으면 5초마다 다시 시도만 한다.

Raw data — 회차 밖에도 live_tap 과 같은 형식으로 data/live_raw/<시각>_keep.bin 에 남긴다(회차 밖 RF 탐색을 나중에 다시 계산할 수 있게,
실험 세션 12-03). 한 시간마다 새 파일, --keep-hours(기본 24시간)보다 오래된 '_keep' 파일만 지운다 — 실행기 파일은 건드리지 않는다.
남은 공간이 MIN_FREE_GB(20, tools/archive_raw.py ensure_space 의 최소와 같음)보다 적으면 오래된 '_keep' 파일부터 더 지운다.
24시간 안의 _keep 파일은 archive_raw.py(50 GB 아래면 오래된 날부터 구글 드라이브로)의 대상이기도 하다.
하루 약 3.6 GB(셀 16대 기준 12-02 실측 분당 약 2.5 MB).
쓰지 않는 것 — 충전 유지가 읽는 잔량 파일(회차 밖 충전 동작을 바꾸지 않으려고). 장비(플러그 · LabSat · 드라이브)에 명령을 보내지 않는다.

쓰기(장비 venv, cell-bench 폴더에서):  python -X utf8 tools/live_keeper.py [--layout Y] [--every 5]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cellbench import proc  # noqa: E402
from cellbench.cells import PORT_REQUEST, PortBusy  # noqa: E402
from cellbench.config import Config  # noqa: E402
from cellbench.control import write_json_atomic  # noqa: E402
from motionbench import charge, qc_live  # noqa: E402
from motionbench.live_tap import DATA as RAW, LiveTap  # noqa: E402

WATCH = "watch"          # 회차 밖 실시간 보기 — 결과판이 '회차 밖'으로 그린다
SUFFIX = "_keep"         # 이 기록기가 쓴 Raw data 파일 이름 꼬리 — 지울 때 이것만 지운다
ROTATE_S = 3600.0
YIELD_S = 60.0           # 표지를 받고 포트를 놓은 뒤 다시 쥐지 않는 시간(새 표지마다 다시 센다)
MIN_FREE_GB = 20.0
WATCH_FILE = qc_live.QC_FILE.with_name("watch_now.json")   # qc_now.json 옆 — 결과판 서버만 읽는다       # tools/archive_raw.py ensure_space(min_gb=20) 과 같은 바닥


def log(msg: str) -> None:
    proc.console(f"{time.strftime('%H:%M:%S')} {msg}")


def lock_held(path: Path) -> bool:
    """다른 프로그램이 이 잠금(cellbench.proc.acquire_lock)을 쥐고 있나 — 쥐지 않고 읽기만 해서 본다."""
    try:
        with open(path, "rb") as f:
            f.read(1)
        return False
    except PermissionError:
        return True
    except OSError:               # 파일 없음 등 — 아무도 쥐지 않았다
        return False


def watch_frame(qc: qc_live.QcLive, now: float, layout_claim: str | None = None) -> dict:
    """QcLive 한 장을 '회차 밖'으로 바꾼다 — 단계 키만 watch. 배치 밖 셀 값(stray_values)도 cells 에 더한다(이 파일은 화면만 읽음)."""
    fr = qc.frame(now)
    for s, x in (fr.get("stray_values") or {}).items():
        fr["cells"].setdefault(s, {**x, "dock": None})
    fr["step"] = {**fr["step"], "key": WATCH, "index": None}
    fr["test"] = None
    fr["watch"] = True
    if layout_claim:                                   # 사람이 '지금 독 배치가 이 이름과 같다'고 정해 준 때만 칸 자리를 주장한다
        fr["conditions"] = {**fr.get("conditions", {}), "layout_source": {"from": "last_run", "name": layout_claim, "at": None}}
    return fr


class Keeper:
    def __init__(self, layout: str, every: float, lock: Path = charge.LOOP_LOCK, qc_file: Path = None,
                 make_tap=None, claim: bool = False, raw: Path = RAW, keep_hours: float = 24.0,
                 request: Path = PORT_REQUEST) -> None:
        self.layout, self.every, self.lock, self.qc_file = layout, every, lock, qc_file or WATCH_FILE
        self.lock_seen = 0
        self.raw, self.keep_hours = raw, keep_hours
        # bind_wait=0 — 이 기록기는 포트를 기다리지 않는다(기다리는 동안 수집 잠금을 못 보면 실행기를 막는다)
        self.make_tap = make_tap or (lambda qc: LiveTap(Config(), self._raw_path(), qc, bind_wait=0))
        self.rotate_at = 0.0
        self.request = request
        self.req_seen = self._req_mtime()                # 켜기 전에 남은 표지는 지난 일
        self.quiet_until = 0.0
        self.tap = None
        self.qc = None
        self.next_try = 0.0
        self.next_write = 0.0
        self.busy_said = False
        self.claim = claim

    def _req_mtime(self) -> float:
        try:
            return self.request.stat().st_mtime
        except OSError:
            return 0.0

    def _raw_path(self) -> Path:
        self.raw.mkdir(parents=True, exist_ok=True)
        self._prune()
        return self.raw / f"{time.strftime('%Y%m%d-%H%M%S')}{SUFFIX}.bin"

    def _prune(self, now: float | None = None, free_gb=None) -> list[Path]:
        """keep_hours 보다 오래된 이 기록기의 파일('_keep.bin')만 지운다. 남은 공간이 MIN_FREE_GB 아래면 오래된 _keep 부터 더.
        지운 목록을 돌려준다."""
        import shutil
        now = time.time() if now is None else now
        free_gb = free_gb or (lambda: shutil.disk_usage(self.raw).free / 1024 ** 3)
        gone = []
        files = sorted(self.raw.glob(f"*{SUFFIX}.bin"))
        for f in files:
            try:
                if now - f.stat().st_mtime > self.keep_hours * 3600 or free_gb() < MIN_FREE_GB:
                    f.unlink()
                    gone.append(f)
            except OSError:
                pass
        if gone:
            log(f"오래된 Raw data {len(gone)}개를 지움(_keep 파일만, {self.keep_hours:g}시간 넘음)")
        return gone

    def _release(self, why: str) -> None:
        if self.tap is not None:
            self.tap.stop()
            self.tap.done.wait(3)
            self.tap = None
            log(f"포트를 놓음 — {why}")
        try:
            self.qc_file.unlink()                      # 회차 밖 값이 회차 중 화면에 남지 않게
        except OSError:
            pass

    def step(self, now: float | None = None) -> str:
        """한 번 돌기. 돌려주는 값: 'yield'(실행기에 양보) · 'hold'(쥐고 씀) · 'busy'(다른 프로그램이 포트) · 'idle'."""
        now = time.time() if now is None else now
        if lock_held(self.lock):
            self.lock_seen += 1
            if self.lock_seen >= 2 or self.tap is None:  # 한 번만 보이면 충전 유지의 잠깐 쥐기일 수 있다
                self._release("수집 실행기 잠금이 걸림(회차 시작)")
                self.next_try = 0.0
                return "yield"
            return "hold"
        self.lock_seen = 0
        m = self._req_mtime()
        if m > self.req_seen:                              # 다른 프로그램이 포트를 청함
            self.req_seen = m
            self.quiet_until = now + YIELD_S
            try:
                who = self.request.read_text(encoding="utf-8").split()[0]
            except (OSError, IndexError):
                who = "?"
            self._release(f"다른 프로그램(pid {who})이 포트를 청함 — {YIELD_S:g}초 비켜 줌")
        if now < self.quiet_until:
            return "yield"
        if self.tap is not None and now >= self.rotate_at:
            self._release("한 시간 — 새 Raw data 파일로")
        if self.tap is not None and self.tap.done.is_set():
            self.tap = None
            log("수신이 멈춤 — 다시 쥔다")
        if self.tap is None:
            if now < self.next_try:
                return "busy"
            try:
                self.qc = qc_live.QcLive(qc_live.layout(self.layout), now, set_name=self.layout.split("-")[0],
                                         layout_name=self.layout)
                self.tap = self.make_tap(self.qc)
            except PortBusy as e:
                if not self.busy_said:
                    log(f"포트를 못 쥠 — 5초마다 다시 시도: {e}")
                    self.busy_said = True
                self.next_try = now + 5
                return "busy"
            self.tap.start()
            self.busy_said = False
            self.rotate_at = now + ROTATE_S
            self.next_write = now + 2                  # 셀이 몇 개 들어온 뒤 첫 장
            log("포트를 쥠 — 회차 밖 실시간 보기 시작")
        if now >= self.next_write:
            try:
                write_json_atomic(self.qc_file, watch_frame(self.qc, now, self.layout if self.claim else None))
            except (OSError, ValueError) as e:
                log(f"watch_now 쓰기 실패 — {e}")
            self.next_write = now + self.every
        return "hold"

    def close(self) -> None:
        self._release("기록기 끝")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--layout", default="Y", help="배치 이름(motionbench/dock_layout.json) — 셀 자리 표시에 쓴다")
    ap.add_argument("--claim-layout", action="store_true",
                    help="지금 독 배치가 --layout 과 같다고 화면에 알린다(칸 자리 그림을 그린다). 모르면 쓰지 않는다 — 화면은 번호 순 카드")
    ap.add_argument("--keep-hours", type=float, default=24.0, help="이 기록기의 Raw data(_keep.bin)를 남기는 시간(기본 24)")
    ap.add_argument("--every", type=float, default=5.0, help="watch_now 쓰는 간격 초(기본 5 — 클라우드 쓰기 간격)")
    a = ap.parse_args()
    proc.safe_stdio()
    k = Keeper(a.layout, a.every, claim=a.claim_layout, keep_hours=a.keep_hours)
    log(f"늘 켜진 기록기 시작 · 잠금 {k.lock} · {k.qc_file} · {a.every:g}초마다")
    try:
        while True:
            try:
                k.step()
            except Exception as e:                     # noqa: BLE001 — 기록기는 무엇이 나도 살아 있어야 한다
                log(f"오류 — 포트를 놓고 5초 뒤 다시: {type(e).__name__}: {e}")
                k._release("오류")
                k.next_try = time.time() + 5
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        k.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
