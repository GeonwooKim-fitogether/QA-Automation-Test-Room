"""원격 제어 — 결과판 서버가 명령을 파일로 남기고, 시험 프로그램이 20초마다 집어 간다.

두 프로세스(serve_board · run_cycle)를 소켓으로 묶지 않고 파일 하나로 잇는다. 어느 쪽이 죽어도
다른 쪽이 영향받지 않고, 명령이 "받아들여졌는지"는 control_ack.json 으로 확인한다.

명령:
  plug_on    지금 플러그를 켠다. 방전 중이면 방전을 끝내고 충전으로 넘어간다
  plug_off   지금 플러그를 끈다. 충전 중이면 만충으로 치고 다음 사이클로 넘어간다
  stop_safe  플러그를 켠 채(충전 쪽이 안전) 프로그램을 멈춘다. 다시 시작은 PC 에서

PIN: 원격 명령은 Tailscale(내 기기만 통하는 사설망) 뒤에 있지만, 플러그를 끄는 명령은 실수 한 번이
셀 24대를 방전시킬 수 있어 PIN 을 한 번 더 받는다. PIN 은 Windows 자격 증명 관리자에 둔다.
실패 횟수는 서버 전체에 하나로 센다 — 보낸 사람(헤더)마다 세면 헤더만 바꿔 잠금을 피할 수 있다(QA H-3, 10-10).
안전 정지는 잠금 중에도 맞는 PIN 이면 통과한다 — 남이 틀린 PIN 을 넣어 내 안전 정지를 막지 못하게(QA H-2).

명령에는 보낸 시각이 붙는다. 시험 프로그램은 자기가 시작하기 전에 보낸 명령과 command_max_age_s(기본 15분)보다
오래된 명령을 실행하지 않고 버린다(QA C-1 — 엔진이 멈춘 동안 받은 명령이 몇 시간 뒤 재시작 때 실행되던 것).
엔진이 시작한 뒤에 보낸 명령은 추출처럼 바빠 몇 분 늦게 집어 가도 실행한다(QA N-1).
잠금 중 안전 정지 시도는 30초에 1번만 받고, 맞혀도 잠금은 풀지 않는다(QA N-2 — 그 경로로 PIN 을 무제한 대입하던 것).
"""
from __future__ import annotations

import hmac
import json
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

COMMANDS = {"plug_on": "플러그 켜기", "plug_off": "플러그 끄기", "stop_safe": "안전 정지"}


class StopRequested(Exception):
    """사용자가 원격으로 안전 정지를 요청했다."""


DEFAULT_DATA = Path(__file__).resolve().parents[1] / "data"


WATCH_FRESH_S = 30.0   # 늘 켜진 기록기(tools/live_keeper.py)의 watch_now.json 을 '살아 있음'으로 보는 나이(5초마다 씀)


def live_source(folder: Path, now: float | None = None) -> Path:
    """결과판이 올릴 실시간 파일 — 시험 중이면 qc_now.json, 시험이 없으면(파일 없음 · idle) 늘 켜진 기록기의 watch_now.json
    (WATCH_FRESH_S 안에 쓰였을 때만). 실행기 · 충전 유지 · 백업은 이 함수를 쓰지 않고 qc_now.json 만 본다."""
    import json
    now = time.time() if now is None else now
    qc, watch = folder / "qc_now.json", folder / "watch_now.json"
    try:
        d = json.loads(qc.read_text(encoding="utf-8"))
        st = d.get("step") if isinstance(d, dict) else None
        if not (isinstance(st, dict) and st.get("key") == "idle"):
            return qc
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return qc                                      # 쓰는 중 · 깨짐 — 원래대로 qc_now 를 보게 둔다
    try:
        if now - watch.stat().st_mtime <= WATCH_FRESH_S:
            return watch
    except OSError:
        pass
    return qc


def live_dir(data: Path | None = None) -> Path:
    r"""1~2초마다 다시 쓰는 실시간 파일(qc_now.json · rail_batt.json)을 두는 폴더.
    2026-11-06 확인 시험: 같은 쓰기를 C:\Dev 안에서 하면 파일 감시 드라이버의 커널 메모리(FMsl · File · MmCa · CBfs)가 50분에
    54~68 MB 늘었고, C:\Dev 밖(%TEMP%)에서 하면 10 MB(쓰기 없음과 같은 수준)였다(cell-bench/data/collect_20261105/leak_test.log).
    그래서 기본 데이터 폴더를 쓸 때는 %LOCALAPPDATA%\cellbench\live 에 둔다. 다른 폴더(시험의 tmp, 서버의 --data)를 주면
    그 폴더를 그대로 쓴다. CELLBENCH_LIVE_DIR 로 바꿀 수 있다. 판정 · 기록 파일은 그대로 data 에 둔다."""
    data = Path(data) if data is not None else DEFAULT_DATA
    env = os.environ.get("CELLBENCH_LIVE_DIR")
    if env:
        d = Path(env)
    elif os.environ.get("LOCALAPPDATA") and data.resolve() == DEFAULT_DATA:
        d = Path(os.environ["LOCALAPPDATA"]) / "cellbench" / "live"
    else:
        return data
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return data
    return d


def write_json_atomic(path: Path, payload: dict, tries: int = 10) -> bool:
    """임시 파일에 쓴 뒤 바꿔치기. 임시 파일 이름은 부를 때마다 다르다 — 이름이 하나뿐이면 두 요청이 동시에 쓸 때
    한쪽이 다른 쪽의 임시 파일을 가져가 FileNotFoundError 로 처리기가 죽었다(QA M-8). 실패하면 False, 예외는 내지 않는다."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        return False
    try:
        for _ in range(tries):
            try:
                os.replace(tmp, path)
                return True
            except PermissionError:          # Windows: 다른 쪽이 그 파일을 읽는 중
                time.sleep(0.05)
            except OSError:
                return False
        return False
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass                              # 바꿔치기에 성공했으면 이미 없다


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class ControlInbox:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cmd_path = self.dir / "control.json"
        self.ack_path = self.dir / "control_ack.json"

    # 서버 쪽
    def post(self, cmd: str, source: str, set_id=None) -> dict | None:
        """명령을 파일로 남긴다. 쓰지 못하면 None(받지 못한 명령을 받았다고 답하지 않게).
        set_id 를 주면 "set" 칸을 붙인다(다중 세트 명세 2-7) — 주지 않으면 지금과 같은 내용이다."""
        if cmd not in COMMANDS:
            raise ValueError(f"알 수 없는 명령 {cmd}")
        payload = {"cmd": cmd, "source": source, "t": time.time()}
        if set_id is not None:
            payload["set"] = set_id
        return payload if write_json_atomic(self.cmd_path, payload) else None

    def pending(self) -> dict | None:
        return read_json(self.cmd_path) if self.cmd_path.exists() else None

    def last_ack(self) -> dict | None:
        return read_json(self.ack_path) if self.ack_path.exists() else None

    # 시험 프로그램 쪽
    def take(self) -> dict | None:
        if not self.cmd_path.exists():
            return None
        cmd = read_json(self.cmd_path)
        for _ in range(10):
            try:
                self.cmd_path.unlink()
                break
            except PermissionError:
                time.sleep(0.05)
            except FileNotFoundError:
                break
        return cmd

    def ack(self, cmd: str, result: str) -> None:
        write_json_atomic(self.ack_path, {"cmd": cmd, "result": result, "t": time.time()})


def command_time(cmd: dict | None) -> float | None:
    """명령을 보낸 시각(초). 로컬 파일은 t, 클라우드 표는 requested_at(ISO). 모르면 None."""
    if not isinstance(cmd, dict):
        return None
    t = cmd.get("t")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return float(t)
    at = cmd.get("requested_at")
    if isinstance(at, str) and at:
        try:
            return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def command_expired(cmd: dict | None, max_age_s: float, now: float | None = None,
                    since: float | None = None) -> str | None:
    """실행하면 안 되는 명령이면 그 이유 한 줄, 아니면 None. 보낸 시각을 모르면 나이를 잴 수 없으니 버린다.
    since(엔진이 시작한 시각)보다 먼저 보낸 명령은 엔진이 없던 동안 받은 것이라 버린다."""
    t = command_time(cmd)
    if t is None:
        return "보낸 시각을 모름"
    if since is not None and t < since:
        return (f"엔진 시작({time.strftime('%H:%M:%S', time.localtime(since))}) 전에 보낸 명령 · "
                f"{time.strftime('%H:%M:%S', time.localtime(t))} 보냄")
    age = (time.time() if now is None else now) - t
    if age > max_age_s:
        return f"{time.strftime('%H:%M:%S', time.localtime(t))} 보냄 · {age:.0f}초 지남(한도 {max_age_s:.0f}초)"
    return None


class PinGuard:
    """PIN 대조 + 연속 실패 잠금. 5번 틀리면 10분 동안 시도를 받지 않는다.

    실패는 서버 전체에 하나로 센다 — who 는 기록용으로만 받고 잠금 판단에 쓰지 않는다(헤더 위조 우회 방지, QA H-3).
    allow_locked=True(안전 정지)면 잠금 중에도 맞는 PIN 은 통과한다. 틀리면 실패로 세기만 한다(QA H-2)."""

    _ALL = "*"

    def __init__(self, pin: str | None, max_fail: int = 5, lock_s: float = 600, locked_stop_gap_s: float = 30.0):
        self.pin, self.max_fail, self.lock_s = pin, max_fail, lock_s
        self.locked_stop_gap_s = locked_stop_gap_s        # 잠금 중 안전 정지 시도 간격 (QA N-2)
        self._fails: dict[str, list[float]] = {}
        self._stop_try = -1e18                             # 잠금 중 마지막 안전 정지 시도 시각
        self._mu = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.pin)

    def _recent(self, now: float) -> list[float]:
        recent = [t for t in self._fails.get(self._ALL, []) if now - t < self.lock_s]
        self._fails[self._ALL] = recent
        return recent

    def locked(self, who: str = "", now: float | None = None) -> bool:
        now = now or time.time()
        with self._mu:
            return len(self._recent(now)) >= self.max_fail

    def stop_wait(self, now: float | None = None) -> float:
        """잠금 중 안전 정지를 다시 시도하려면 기다려야 하는 초. 잠금이 아니거나 기다릴 것이 없으면 0."""
        now = now or time.time()
        with self._mu:
            if len(self._recent(now)) < self.max_fail:
                return 0.0
            return max(0.0, self.locked_stop_gap_s - (now - self._stop_try))

    def left(self, now: float | None = None) -> int:
        """잠기기까지 남은 시도 횟수."""
        now = now or time.time()
        with self._mu:
            return max(0, self.max_fail - len(self._recent(now)))

    def check(self, who: str, given: str, now: float | None = None, allow_locked: bool = False) -> bool:
        now = now or time.time()
        if not self.enabled:
            return False
        with self._mu:
            locked = len(self._recent(now)) >= self.max_fail
            if locked and not allow_locked:
                return False
            if locked:                                     # 잠금 중 안전 정지 — 30초에 1번만, 맞혀도 잠금은 그대로 (QA N-2)
                if now - self._stop_try < self.locked_stop_gap_s:
                    return False
                self._stop_try = now
            ok = hmac.compare_digest(str(given or ""), self.pin)
            if ok and not locked:
                self._fails.pop(self._ALL, None)
            elif not ok:
                self._fails.setdefault(self._ALL, []).append(now)
            return ok
