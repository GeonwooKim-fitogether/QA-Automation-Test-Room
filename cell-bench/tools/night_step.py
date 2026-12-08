"""밤 레일 한 단계를 사람 판단 없이 끝까지 — 실행기 띄우기 · 출발 전 확인 실패 셀 재부팅 · 과부하 바로 읽기 (R&D 초안 2026-12-08, 총괄 ① · ② · ④).

넣을 자리: cell-bench/tools/night_step.py. 아직 설치 안 됨 — QA · Red A · 사용자 답 뒤에. 장비로 돌린 적 없다.

하위 명령
  run        run_motion.py long 을 자식으로 띄운다(승인 파일은 미리 dev/long-approval.json 에 둔다). 끝나면:
               ① 끝 표지(data/motion_end.json)를 POLL_S 마다 읽어 이 실행의 끝을 확인하고, 곧바로 overload_read 를 부른다(④).
               ② 끝난 이유가 '출발 전 확인 실패'이고 그 확인이 '위치 없음'만이며(실제 하늘 0) 장면 셀 수 + 위치 없음 수 = 기대일 때만
                  (모자란 셀이 모두 '위치 없음'으로 기록에 있을 때 — 기록이 없는 셀은 재부팅이 고치지 못한다, QA 12-08 조건 5) — 그 셀만 원격
                  재부팅(0x26) → 실시간 복귀 확인 → LabSat 멈춤 → 실행기를 다시 띄운다. 최대 --retries 번(기본 2).
                  재부팅으로 한 셀도 복귀하지 못했으면(주소 모름 포함) 다시 띄우지 않는다. 재부팅 전에도 멈춤 파일을 본다(조건 7).
               ③ 그 밖의 끝(정상 · 멈춤 파일 · 충전 기준 · 시각 무효 · 경고 · 모르는 예외)은 다시 돌리지 않는다.
                  과부하 읽기에서 0x603F ≠ 0 이면 경고 — 정상 끝이어도 끝 코드 3 으로 드러내고 다시 돌리지 않는다(Fault reset 하지 않음,
                  QA 4 · Red A 2). 과부하 읽기는 잠금이 바쁘면 1초마다 10초까지 다시 부른다(Red A 6).
               ④ 시험 중 끈 독 플러그가 끝에 켜짐으로 확인되지 않으면 한 번 더 켜고 끝 코드 4 로 멈춘다(Red A 7).
               --depart-skip 에 data/no_charge.json 의 셀을 스스로 더하고, 끝 기록에 '뺀 셀 — 꺼질 수 있음 · 아침 사람 확인'을 남긴다
               (Red A 9 · 10). --retries 는 0 ~ 3 만 받는다(Red A 8).
             실행기가 도는 동안 이 창의 Ctrl+C 는 실행기만 받는다(이 프로그램은 그동안 Ctrl+C 를 무시하고 실행기가 정리를 마칠 때까지
             기다린다 — QA 12-08 조건 2). 실행기가 끝난 뒤의 Ctrl+C 는 이 프로그램만 끝낸다(재부팅 · 다시 띄우기를 하지 않음).
  wake       셀 기록을 뽑은 뒤처럼 측정으로 돌아오지 않은 레일 독 셀(잔량 파일에서 STALE_S 넘게 실시간 기록 없음)을 주소로 깨워 0x26 만 보낸다.
               대상은 --rail-set 세트(+ --rail-add) 안에서만 고르고(Red A 12-08 R2), --cells 로 고를 수 있다. 셀마다 최대 --retries 번(기본 2). 지우기(0x13) · 받기(0x12) · 상태(0x11) 프레임은 이 파일에 없다.
  wait-end   실행기를 따로 띄웠을 때 — 끝 표지를 POLL_S 마다 읽다가 --since 뒤의 끝이 보이면 곧바로 overload_read.

멈춤은 data/motion_stop 파일 하나로만(②) — 이 파일이 있으면 run 은 시작도 다시 돌리기도 하지 않는다. 실행기도 서 있는 자리에서 정리하고 끝낸다.
재부팅 · 깨우기는 PC 전역 드라이브 잠금과 data/motion.lock 을 쥔 채로만 보내고, 모든 셀이 끝날 때까지 놓지 않는다(Red A 4).
재부팅으로 세는 것은 인사말 시리얼이 그 셀일 때만이다(Red A 5) — 다른 셀이 붙으면 측정으로만 돌려보내고 다시 보내지 않는다.
주소는 live_tap 이 잔량 파일(rail_batt.json)에 적는 셀별 마지막 주소(charge.snapshot 의 ip, 이번 초안에서 더함)를 쓴다.
기록: data/night_step_<시각>.json (단계마다 실행 · 재부팅 · 과부하 결과).

사용 (cell-bench 에서, 늘 -NoExit 창 안에서):
  ..\\.venv\\Scripts\\python.exe -X utf8 tools\\night_step.py run --depart-expect 23 --depart-skip 10686,10690 --rail-set Y --rail-add 10781
  ..\\.venv\\Scripts\\python.exe -X utf8 tools\\night_step.py wake --rail-set Y --rail-add 10781
  ..\\.venv\\Scripts\\python.exe -X utf8 tools\\night_step.py wait-end --since 1765190000
끝 코드: 0 = 정상 끝(이동 목록 다 됨 · 충전 기준 멈춤, 0x603F = 0) · 1 = 다시 돌리지 않는 실패
          · 2 = 출발 전 확인 실패를 다시 돌리지 못함(다시 돌리기를 다 씀 · 재부팅 복귀 0 · 다시 돌릴 조건 아님)
          · 3 = 경고(정상 끝 · 멈춤 파일 끝이어도 0x603F ≠ 0 · 과부하 못 읽음 — wait-end 도 같음) · 4 = 끝에 플러그 안 켜짐 · 5 = 멈춤 파일.
Ctrl+C 는 실행기 방향이 반대일 때만(실행기가 정리 경로를 탄다). 평소 멈춤은 멈춤 파일, 비상은 전원 스위치.
"""
from __future__ import annotations

import argparse
import json
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]          # cell-bench
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

DATA = BENCH / "data"
STOP_FILE = DATA / "motion_stop"                     # run_motion.STOP_FILE 과 같은 자리
END_FILE = DATA / "motion_end.json"                  # run_motion.END_FILE 과 같은 자리
PY = BENCH.parent / ".venv" / "Scripts" / "python.exe"
OVERLOAD = BENCH / "tools" / "overload_read.py"      # rnd-scene1202/overload_read.py 4d6992b0 을 넣는다
POLL_S = 1.0             # 끝 표지 읽는 간격 — 12-07 밤에는 파일 변화 감시가 끝을 놓쳐 과부하를 23분 늦게 읽었다
END_WAIT_S = 120.0       # run: 자식이 끝난 뒤 끝 표지를 이만큼 기다린다(결과 JSON 쓰기 뒤에 쓰므로 보통 바로 있다)
STALE_S = 30.0           # wake: 잔량 파일에서 이보다 오래 실시간 기록이 없는 레일 독 셀을 '측정 미복귀'로 본다
RETURN_S = 120.0         # 재부팅 뒤 실시간 복귀를 기다리는 상한(12-07 실측 16 ~ 25초 · 90초 재부팅)
ACCEPT_S = 25.0          # 깨우기 뒤 TCP 접속을 기다리는 상한(wake_resume_ip 와 같음)
WAKE_PORT = 9999
DEPART_FAIL = "출발 전 확인 실패"
GOOD = ("오래 왕복 다 됨", "충전 기준으로 멈춤")
STOPPED = "멈춤 파일로 멈춤"
OVERLOAD_BUSY_S = 10.0   # 과부하 읽기가 잠금 바쁨이면 이만큼 1초마다 다시
RETRIES_MAX = 3          # --retries 는 0 ~ 3 만 (Red A 12-08 조건 8)
RC_WARN = 3              # 정상 끝 · 멈춤 파일 끝이어도 0x603F ≠ 0 (Red A 12-08 조건 2 의 예 '3')
RC_PLUG = 4              # 끝난 뒤 독 플러그가 켜지지 않음 — 한 번 더 켜 봤다 (Red A 12-08 조건 7)


def say(m: str) -> None:
    print(time.strftime("%H:%M:%S"), m, flush=True)


# ---------- 끝 표지 · 과부하 (④) ----------

def wait_end(since: float, limit_s: float, poll_s: float = POLL_S, read=lambda: _json(END_FILE), sleep=time.sleep,
             clock=time.time) -> dict | None:
    """끝 표지에 since 뒤의 끝이 보이면 그 내용을, limit_s 안에 없으면 None. 파일 변화가 아니라 내용(t)을 읽는다."""
    stop = clock() + limit_s
    while True:
        doc = read()
        if doc and float(doc.get("t") or 0) > since:
            return doc
        if clock() >= stop:
            return None
        sleep(poll_s)


def overload(run=subprocess.run, busy_s: float = OVERLOAD_BUSY_S, sleep=time.sleep, clock=time.time) -> dict:
    """overload_read 를 곧바로 부른다 — 한 줄 JSON 을 그대로 담는다. 잠금이 바빠 못 읽었으면(끝 코드 1 · 읽은 값 없음) 1초마다
    busy_s 초까지 다시 부른다 — 끝 표지는 실행기가 잠금을 놓기 전에 쓰이므로 wait-end 가 너무 일찍 부를 수 있다(Red A 12-08 조건 6)."""
    t0 = clock()
    tries = 0
    while True:
        tries += 1
        try:
            p = run([str(PY), "-X", "utf8", str(OVERLOAD)], cwd=str(BENCH), capture_output=True, text=True, encoding="utf-8", timeout=60)
            line = next((ln for ln in reversed(p.stdout.splitlines()) if ln.strip().startswith("{")), "")
            out = json.loads(line) if line else {"raw": p.stdout[-400:]}
            out["rc"] = p.returncode
        except Exception as e:
            out = {"rc": None, "error": f"{type(e).__name__}: {e}"}
        busy = out.get("rc") == 1 and not out.get("reads")
        if not busy or clock() - t0 >= busy_s:
            break
        sleep(1.0)
    out["tries"] = tries
    out["s"] = round(clock() - t0, 1)
    return out


def warned(ov: dict) -> bool:
    """0x603F 가 0 이 아니면 경고 · 고장 — 다시 돌리지 않는다. 못 읽었으면(None) 경고로 본다."""
    reads = ov.get("reads") or {}
    err = next((v for k, v in reads.items() if k.startswith("0x603F")), None)   # overload_read 4d6992b0: '0 (0x0000)  (raw 0000)'
    head = str(err).split(maxsplit=1)[0] if err else ""
    return not head.isdigit() or int(head) != 0


# ---------- 재부팅 · 깨우기 (① · 0x26 만) ----------

class _Held:
    """재부팅 · 깨우기 동안 쥔 잠금 둘 — 끝날 때 함께 놓는다."""

    def __init__(self, drive, lock):
        self.drive, self.lock = drive, lock

    def release(self) -> None:
        try:
            self.lock.close()
        finally:
            self.drive.release()


def hold_motor() -> tuple[_Held | None, str | None]:
    """PC 전역 드라이브 잠금(drive_lock — 다른 체크아웃의 run_motion 도 막는다)과 이 폴더의 data/motion.lock 을 쥔다.
    재부팅 · 깨우기가 끝날 때까지 놓지 않는다 — 그 사이 실행기가 뜨지 못한다(Red A 12-08 조건 4). 못 쥐면 (None, 까닭)."""
    from cellbench import proc
    from motionbench import drive_lock
    try:
        drive = drive_lock.take_drive("night_step 재부팅")
    except drive_lock.Busy as e:
        return None, f"드라이브 잠금 바쁨 — {e}"
    lock = proc.acquire_lock(DATA / "motion.lock")
    if lock is None:
        drive.release()
        return None, "motion.lock 바쁨 — 실행기가 돌고 있다"
    return _Held(drive, lock), None


def address(doc: dict | None, serial: int) -> tuple[str | None, str | None]:
    """잔량 파일에서 셀의 마지막 주소 — (주소, 못 쓰는 이유). 그 주소를 더 늦게 쓴 다른 셀이 있으면 쓰지 않는다(주소가 넘어갔다)."""
    cells = (doc or {}).get("cells") or {}
    me = cells.get(str(serial))
    if not me or not me.get("ip"):
        return None, f"셀 {serial} 의 주소를 모른다(잔량 파일에 ip 없음)"
    later = [s for s, c in cells.items() if s != str(serial) and c.get("ip") == me["ip"] and float(c.get("t") or 0) > float(me.get("t") or 0)]
    if later:
        return None, f"주소 {me['ip']} 를 셀 {' · '.join(later)} 이 더 늦게 썼다 — 주소가 넘어갔을 수 있다"
    return me["ip"], None


def heard_after(doc: dict | None, serial: int, t: float) -> bool:
    c = ((doc or {}).get("cells") or {}).get(str(serial)) or {}
    return float(c.get("t") or 0) > t


def send_reset(ip: str, want: int, pc_ip: str, port: int) -> dict:
    """깨우기(UDP 9999) → 그 주소의 TCP 접속 → 인사말 읽기 → 0x26 → 응답 읽고 닫기.
    재부팅으로 세는 것은 인사말 시리얼 = want 일 때만이다(Red A 12-08 조건 5). 시리얼이 다르거나 인사말을 못 읽은 접속은 재부팅으로
    세지 않고(sent_0x26 없음 · serial_mismatch 기록) 다시 시도하지도 않는다. 다만 그 셀도 깨우기(0x10)로 측정이 이미 멈췄으므로
    cells._send_back 과 같이 0x26 으로 측정에 돌려보낸다 — 그냥 끊으면 TCP 대기로 남아 측정을 하지 않는다(FMEA 6.3).
    다른 주소가 붙은 접속도 같다."""
    from cellbench import protocol as P
    out = {"ip": ip, "want": want}
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:                                         # 혼자만 묶는다 — SO_REUSEADDR 이면 셀 기록 뽑기(cells.py, 같은 포트)와 Windows 가 같은 포트를
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):   # 둘에게 내줘 접속을 서로 가로챈다(QA 12-08 셋째 나 · Red A R2 B4). hr_pair.py 와 같은 방식
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        srv.bind((pc_ip, port))
        srv.listen(4)
    except OSError as e:                         # 못 묶으면 깨우기 · 0x26 을 보내지 않고 기록만 — 예외로 새지 않는다
        srv.close()
        out["refused"] = out["why"] = f"TCP {port} 를 혼자 묶지 못함(다른 프로그램이 쓰는 중 — 셀 기록 뽑기 등): {e} — 보내지 않음"
        return out
    srv.settimeout(ACCEPT_S)
    try:
        try:
            snd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                snd.bind((pc_ip, 0))
                snd.sendto(P.wake_frame(), (ip, WAKE_PORT))
            finally:
                snd.close()
        except OSError as e:
            out["why"] = f"깨우기를 보내지 못함: {e}"
            return out
        out["wake_at"] = time.time()
        stop = time.time() + ACCEPT_S
        while time.time() < stop:
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                break
            with conn:
                conn.settimeout(6)
                try:
                    raw = conn.recv(P.HELLO_LEN)
                    hello = P.parse_hello(raw) or {}
                    conn.sendall(P.frame(P.MSG_RESET_NORMAL))
                    conn.settimeout(3)                   # cells._send_back 과 같이 — 응답을 읽고 닫는다. 받지 않은 데이터를 남긴 채
                    try:                                 # 닫으면 Windows 가 RST 를 보내 셀이 0x26 을 못 읽을 수 있다(QA 12-08 조건 3)
                        conn.recv(64)
                    except OSError:
                        pass
                except OSError as e:
                    hello = {"error": str(e)}
            if addr[0] != ip:
                out.setdefault("others", []).append({"ip": addr[0], "hello": hello, "sent_back_0x26": "error" not in hello})
                continue
            out["hello"] = hello
            if hello.get("serial") != want:          # 주소가 다른 셀로 넘어갔거나 인사말을 못 읽음 — 재부팅으로 세지 않는다
                out["serial_mismatch"] = hello.get("serial")
                out["why"] = f"{ip} 의 인사말 시리얼 {hello.get('serial')} ≠ {want} — 재부팅으로 세지 않음(측정으로만 돌려보냄)"
                break
            out["sent_0x26"] = time.time()
            break
        if "sent_0x26" not in out and "why" not in out:
            out["why"] = f"{ACCEPT_S:.0f}초 안에 {ip} 의 TCP 접속 없음"
    finally:
        srv.close()
    return out


def reboot(serials: list[int], retries: int = 2, read=None, send=None, sleep=time.sleep, hold=hold_motor) -> dict:
    """셀마다 0x26 → 잔량 파일에서 실시간 복귀 확인. 복귀 못 하면 다시(최대 retries).
    시작할 때 드라이브 잠금 · motion.lock 을 쥐고 모든 셀이 끝날 때까지 놓지 않는다 — 못 쥐면 아무것도 보내지 않는다(Red A 12-08 조건 4)."""
    held, why = hold()
    if held is None:
        return {"refused": f"{why} — 보내지 않음"}
    try:
        return _reboot(serials, retries, read, send, sleep)
    finally:
        held.release()


def _reboot(serials: list[int], retries: int, read, send, sleep) -> dict:
    from cellbench.config import Config
    from motionbench import charge
    read = read or charge.read_batt
    if send is None:
        cfg = Config()
        send = lambda ip, want: send_reset(ip, want, cfg.pc_ip, cfg.port)   # noqa: E731
    res = {}
    for s in serials:
        tries = []
        for k in range(1, retries + 1):
            ip, why = address(read(), s)
            if why:
                tries.append({"try": k, "why": why})
                break
            r = send(ip, s)
            t_sent = r.get("sent_0x26")
            if t_sent:
                stop = time.time() + RETURN_S
                while time.time() < stop and not heard_after(read(), s, t_sent):
                    sleep(2)
                r["returned"] = heard_after(read(), s, t_sent)
                if r["returned"]:
                    r["return_s"] = round(time.time() - t_sent, 1)
            tries.append({"try": k, **r})
            say(f"[REBOOT] 셀 {s} 시도 {k} — " + ("복귀" if r.get("returned") else r.get("why") or "복귀 없음"))
            if r.get("returned") or "serial_mismatch" in r or "refused" in r:   # 시리얼이 다른 주소 · 포트를 못 묶은 셀에는 다시 보내지 않는다
                break
        res[str(s)] = {"ok": bool(tries and tries[-1].get("returned")), "tries": tries}
    return res


def night_cells(rail_set: str, add: str = "", path: Path | None = None) -> set[int]:
    """이번 밤 레일 셀 — dock_layout.json 의 한 세트(--rail-set) 칸 + --rail-add. 재부팅 · 깨우기 대상은 이 안에서만 고른다.
    독 배치 6개 합집합(charge.rail_serials, 72대)을 쓰지 않는다 — 오늘 레일에 없는 셀 · 다른 시험 셀을 깨우지 않으려고(Red A 12-08 R2)."""
    from motionbench import charge
    doc = json.loads(Path(path or charge.LAYOUT).read_text(encoding="utf-8"))
    sets = [k for k in doc if not k.startswith("_")]
    if rail_set not in sets:
        raise SystemExit(f"--rail-set {rail_set!r} 이 dock_layout.json 에 없다 — 있는 것: {' · '.join(sets)}")
    return {int(s) for col in doc[rail_set]["columns"] for s in col} | {int(x) for x in add.split(",") if x.strip()}


def stale(doc: dict | None, serials: set[int], now: float, limit: float = STALE_S) -> list[int]:
    """잔량 파일에서 limit 초 넘게 실시간 기록이 없는(또는 아예 없는) 셀."""
    cells = (doc or {}).get("cells") or {}
    return sorted(s for s in serials if now - float((cells.get(str(s)) or {}).get("t") or 0) > limit)


# ---------- run (① · ② · ④) ----------

def _json(p: Path) -> dict | None:
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def decide(exit_text: str | None, depart: dict | None, ov: dict, attempt: int, retries: int) -> tuple[str, list[int]]:
    """한 번 실행의 끝 → ('done' | 'stop' | 'fail' | 'retry', 재부팅할 셀). 순수 함수 — 시험이 직접 부른다."""
    text = exit_text or ""
    if warned(ov):                                   # 맨 먼저 — 정상 끝 · 멈춤 파일이어도 0x603F ≠ 0 이면 끝 코드 RC_WARN(QA 4 · Red A 2)
        return ("warn" if text in GOOD or text == STOPPED else "fail"), []
    if text == STOPPED or text.startswith("거부 — 멈춤 파일"):
        return "stop", []
    if text in GOOD:
        return "done", []
    if text.startswith(DEPART_FAIL) and retryable(depart):
        return ("retry", list(depart["nofix"])) if attempt < retries else ("fail", [])
    return "fail", []


def retryable(depart: dict | None) -> bool:
    """재부팅이 고칠 수 있는 실패인가 — 통과 아님(2) · 위치 없음 셀이 있고 · 실제 하늘 0 · 장면 셀 + 위치 없음 셀 = 기대.
    마지막 조건이 안 맞으면 모자란 셀의 실시간 기록이 아예 없는 것이라 재부팅이 고치지 못한다(QA 12-08 조건 5). 칸이 없으면 다시 돌리지 않는다.
    장면 셀이 하나도 없으면(전부 위치 없음) LabSat 정지 · 감쇠기 빠짐 같은 바깥 원인이라 재부팅하지 않는다(Red A 12-08 R1, 12-08 12:34 실측)."""
    d = depart or {}
    if d.get("code") != 2 or not d.get("nofix") or d.get("sky") or "scene" not in d or d.get("expect") is None:
        return False
    if len(d["scene"]) < 1:
        return False
    return len(d["scene"]) + len(d["nofix"]) == int(d["expect"])


def run_child(cmd: list[str], cwd: str, popen=subprocess.Popen, sig=signal) -> int:
    """실행기를 자식으로 띄우고 끝날 때까지 기다린다. 그동안 이 프로세스는 Ctrl+C 를 무시한다 — subprocess.run 은 Ctrl+C 에 0.25초 뒤
    자식을 강제 종료해 실행기의 정리(Quick stop → 서보 끄기 → SAFE-OP → 플러그 → 결과 JSON)를 끊는다(QA 12-08 조건 2).
    무시는 자식을 띄운 뒤에 건다 — 무시를 물려받으면 실행기가 Ctrl+C 를 받지 못한다. 띄우기와 무시 사이에 온 Ctrl+C 도 삼킨다."""
    p = popen(cmd, cwd=cwd)
    old = None
    try:
        while True:
            try:
                if old is None:
                    old = sig.signal(sig.SIGINT, sig.SIG_IGN)
                return p.wait()
            except KeyboardInterrupt:                # 자식은 그대로 둔다 — 자식이 자기 정리 경로를 탄다
                say("[RUN] Ctrl+C — 실행기가 정리를 마칠 때까지 기다린다")
    finally:
        if old is not None:
            sig.signal(sig.SIGINT, old)


def plug_problem(info: dict | None) -> str | None:
    """실행 결과의 독 플러그 — 시험 중 껐는데(plug_start off) 끝에 켜짐이 확인되지 않았으면 까닭. 사람이 손으로 다루는 날(skipped)은 문제 아님."""
    if not info or (info.get("plug_start") or {}).get("want") != "off":
        return None
    end = info.get("plug_end")
    if not isinstance(end, dict):
        return "plug_end 기록 없음"
    if end.get("skipped") or end.get("on") is True:
        return None
    return f"끝에 플러그가 켜지지 않음 — {end.get('error') or end}"


def plug_on_again() -> dict:
    """한 번 더 켠다 — 실행기가 끝난 뒤(어댑터를 닫은 뒤)에만 부른다."""
    try:
        from motionbench import charge
        return charge.plug_set(True, say)
    except Exception as e:
        return {"want": "on", "error": f"{type(e).__name__}: {e}"}


def skip_with_no_charge(skip_text: str, nc: dict) -> str:
    """--depart-skip 에 no_charge.json 의 셀을 더한다(wake 와 같게, Red A 12-08 조건 9)."""
    cells = {int(x) for x in skip_text.split(",") if x.strip()} | set(nc)
    return ",".join(str(c) for c in sorted(cells))


def cmd_run(a) -> int:
    from motionbench import charge
    nc = charge.no_charge()
    skip = skip_with_no_charge(a.depart_skip, nc)
    rail = night_cells(a.rail_set, a.rail_add)
    log = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "args": vars(a), "depart_skip": skip, "attempts": [],
           "no_charge": {str(c): w for c, w in nc.items()}, "rail_cells": sorted(rail)}
    path = DATA / f"night_step_{time.strftime('%Y%m%d-%H%M%S')}.json"
    rc = 1
    try:
        for attempt in range(a.retries + 1):
            if STOP_FILE.exists():
                say(f"멈춤 파일이 있다 ({STOP_FILE}) — 시작하지 않음")
                rc = 5
                break
            cmd = [str(PY), "-X", "utf8", "run_motion.py", "long", "--depart-expect", str(a.depart_expect), "--depart-skip", skip]
            t_start = time.time()
            say(f"[RUN] 시도 {attempt + 1} — {' '.join(cmd[3:])}")
            child_rc = run_child(cmd, str(BENCH))
            end = wait_end(t_start, END_WAIT_S)
            ov = overload()
            say(f"[OVERLOAD] {json.dumps(ov, ensure_ascii=False)[:300]}")
            info = _json(Path(end["path"])) if end else None
            depart = ((info or {}).get("moves") or {}).get("depart")
            row = {"try": attempt + 1, "child_rc": child_rc, "end": end, "overload": ov, "depart": depart}
            sc = ((info or {}).get("moves") or {}).get("scene") or {}
            if "lag_s" in sc:                             # 장면 늦음 — 끝 기록에도(총괄 12-08)
                row["scene_lag"] = {k: sc[k] for k in ("lag_s", "lag_n", "lag_spread_s", "scene_zero_wall")}
            verdict, cells = decide(end and end.get("exit"), depart, ov, attempt, a.retries)
            row["verdict"] = verdict
            log["attempts"].append(row)
            say(f"[RUN] 끝 — {end and end.get('exit')} · 판정 {verdict}" + (f" · 재부팅 {cells}" if cells else ""))
            pwhy = plug_problem(info)
            if pwhy:                                      # 셀이 밤새 방전되면 꺼진 셀은 원격으로 못 켠다(12-02) — 한 번 더 켜고 사슬을 멈춘다(Red A 12-08 조건 7)
                row["plug_problem"] = pwhy
                row["plug_again"] = plug_on_again()
                say(f"[PLUG] {pwhy} — 한 번 더 켬: {row['plug_again']} · 다시 띄우지 않음")
                rc = RC_PLUG
                break
            if verdict == "done":
                rc = 0
                break
            if verdict == "stop":
                rc = 5
                break
            if verdict == "warn":
                rc = RC_WARN
                break
            if verdict == "fail":
                rc = 2 if end and str(end.get("exit") or "").startswith(DEPART_FAIL) else 1
                break
            if STOP_FILE.exists():                        # 재부팅 전에도 본다(QA 12-08 조건 7)
                say(f"멈춤 파일이 있다 ({STOP_FILE}) — 재부팅 · 다시 띄우기 하지 않음")
                rc = 5
                break
            outside = [c for c in cells if c not in rail]  # 출발 전 확인은 실시간 기록의 모든 셀을 센다 — 레일 셀만 재부팅(Red A 12-08 R2)
            cells = [c for c in cells if c in rail]
            if outside:
                row["not_rail"] = outside
                say(f"[RUN] 위치 없음 가운데 이번 밤 레일 셀이 아닌 것 {outside} — 재부팅하지 않음")
            if not cells:
                say("[RUN] 재부팅할 레일 셀 없음 — 다시 띄우지 않음")
                rc = 2
                break
            row["reboot"] = reboot(cells, a.retries)
            row["labsat_stop"] = labsat_stop()            # 재생 중이면 다음 재생 명령이 ERR(12-07 17:39) — 다시 띄우기 전에 멈춘다
            back = [s for s, v in row["reboot"].items() if isinstance(v, dict) and v.get("ok")]
            if not back:                                  # 한 셀도 복귀 못 함(주소 모름 · 실행기 잠금 포함) — 같은 실패를 다시 돌지 않는다(조건 5)
                say(f"[RUN] 재부팅으로 복귀한 셀 없음 — 다시 띄우지 않음 · {json.dumps(row['reboot'], ensure_ascii=False)[:200]}")
                rc = 2
                break
    finally:
        log["rc"] = rc
        if nc:                                            # 뺀 셀은 운전 중 20 % 멈춤에서도 빠져 0 % 까지 갈 수 있다(Red A 12-08 조건 10)
            log["no_charge_note"] = " · ".join(f"뺀 셀 {c}({w}) — 꺼질 수 있음 · 아침 사람 확인" for c, w in nc.items())
            say(f"[NOTE] {log['no_charge_note']}")
        path.write_text(json.dumps(log, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        say(f"기록 → {path} · 끝 코드 {rc}")
    return rc


def labsat_stop() -> str:
    try:
        from motionbench import labsat
        return labsat.LabSat().stop()
    except Exception as e:
        return f"멈춤 실패 {type(e).__name__}: {e}"


def cmd_wake(a) -> int:
    from motionbench import charge
    if a.cells:
        cells = [int(x) for x in a.cells.split(",") if x.strip()]
    else:
        if not a.rail_set:
            raise SystemExit("wake 는 --cells 또는 --rail-set 이 필요하다 — 72대 합집합으로 깨우지 않는다(Red A 12-08 R2)")
        skip = set(charge.no_charge()) | {int(x) for x in a.skip.split(",") if x.strip()}
        cells = stale(charge.read_batt(), night_cells(a.rail_set, a.rail_add) - skip, time.time())
    say(f"[WAKE] 측정 미복귀 셀 {cells or '없음'}")
    if not cells:
        return 0
    res = reboot(cells, a.retries)
    path = DATA / f"night_wake_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    say(f"기록 → {path}")
    return 0 if all(v.get("ok") for v in res.values() if isinstance(v, dict)) and "refused" not in res else 1


def cmd_wait_end(a) -> int:
    say(f"[WAIT] 끝 표지 {END_FILE.name} 를 {POLL_S:g}초마다 읽는다(최대 {a.max_min:g}분)")
    end = wait_end(a.since, a.max_min * 60)
    if not end:
        say("끝 표지 없음 — 과부하 읽지 않음")
        return 1
    ov = overload()
    say(f"[END] {end.get('ended_at')} · {end.get('exit')} · 과부하 {json.dumps(ov, ensure_ascii=False)[:300]}")
    return 0 if not warned(ov) else RC_WARN


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--depart-expect", type=int, required=True)
    r.add_argument("--depart-skip", default="")
    r.add_argument("--retries", type=int, default=2, choices=range(0, RETRIES_MAX + 1), metavar="0~3")
    r.add_argument("--rail-set", required=True, help="이번 밤 레일 셀 — dock_layout.json 의 세트 이름(예: Y). 재부팅은 이 셀만")
    r.add_argument("--rail-add", default="", help="세트 밖이지만 이번 밤 레일에 있는 셀(예: 10781)")
    w = sub.add_parser("wake")
    w.add_argument("--cells", default="")
    w.add_argument("--rail-set", default="", help="--cells 가 없으면 꼭 — 이 세트(+ --rail-add)에서 측정 미복귀 셀을 고른다")
    w.add_argument("--rail-add", default="")
    w.add_argument("--skip", default="", help="독에 없는 셀 등 — 충전 안 되는 자리(no_charge.json)는 늘 뺀다")
    w.add_argument("--retries", type=int, default=2, choices=range(1, RETRIES_MAX + 1), metavar="1~3")
    e = sub.add_parser("wait-end")
    e.add_argument("--since", type=float, required=True, help="실행기를 띄운 시각(epoch 초)")
    e.add_argument("--max-min", type=float, default=60.0)
    a = ap.parse_args(argv)
    return {"run": cmd_run, "wake": cmd_wake, "wait-end": cmd_wait_end}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
