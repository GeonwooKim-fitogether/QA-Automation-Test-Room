"""리니어 드라이브 과부하율 읽기 — 읽기만 (총괄 2026-12-07, Red A 조건 ③ · drive_version_read.py 에서 읽는 객체만 바꿈).

4D29h Over load factor(0.1 %, 모터 정격 대비) · 603Fh Error code · 6041h Statusword 를 레일 운전이 끝난 직후에 읽는다.
아래 원래 설명은 drive_version_read.py 그대로다.


QA 12-04(2026-12-04_fw-scenario-qa.md 48행)와 move_list 판정(2026-12-04_move-list.md 61행)이 레일 첫 운전 전에
소프트웨어 버전(0x100A)을 읽어 대조하라고 했다. run_motion.py scan 의 SDO_TABLE 에는 0x100A 가 없다.

하는 일 (run_motion.py scan 보다 좁다):
  ① 실행 폴더 C:\\Dev\\dynamic-bench\\cell-bench 의 motionbench 를 그대로 씀 (지문은 실행 전에 따로 확인)
  ② PC 전역 드라이브 잠금(drive_lock.take_drive) + 실행 폴더 data\\motion.lock 을 쥔다 — 못 쥐면 아무것도 열지 않고 끝 코드 1
  ③ 어댑터를 열고 config_init → 슬레이브 1대 · IDENTITY 대조 → PRE-OP 까지만 (PDO 매핑 · SAFE-OP · OP 없음)
  ④ SDO 읽기만: 0x1008 장치 이름 · 0x1009 하드웨어 버전 · 0x100A 소프트웨어 버전 · 0x1018:04 시리얼
  ⑤ ecat.shut 로 INIT 로 내리고 어댑터를 닫는다. SDO 쓰기 · 출력 PDO 쓰기는 한 줄도 없다.
끝 코드: 0 = 0x4D29 읽음 · 1 = 시작 안 함(잠금 · 시험 중) · 2 = 장비 대조 실패 · 3 = 0x4D29 읽기 실패.
결과는 한 줄 JSON 으로 화면에 찍고, 같은 내용을 data\\drive_version_<시각>.json 에 남긴다.

실행 (cell-bench 에서):  ..\\.venv\\Scripts\\python.exe -X utf8 <rnd-scene1202>\\drive_version_read.py
"""
import json
import sys
import time
from pathlib import Path

BENCH = Path(r"C:\Dev\dynamic-bench\cell-bench")
sys.path.insert(0, str(BENCH))

from motionbench import drive_lock, ecat  # noqa: E402
from cellbench import proc  # noqa: E402

pysoem = ecat.pysoem
READS = [(0x4D29, 0, "over load factor 0.1%"), (0x603F, 0, "error code"), (0x6041, 0, "statusword")]   # SX-DSV03242 4D29h U16 ro · 603Fh U16 · 6041h U16
INT_READS = (0x4D29, 0x603F, 0x6041)


def _text(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


def main() -> int:
    out = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "reads": {}}
    why = ecat.real_blocked()
    if why:
        print(json.dumps({"exit": 1, "why": why}, ensure_ascii=False))
        return 1
    try:
        held = drive_lock.take_drive("overload_read")
    except drive_lock.Busy as e:
        print(json.dumps({"exit": 1, "why": str(e)}, ensure_ascii=False))
        return 1
    code = 3
    try:
        lock = proc.acquire_lock(BENCH / "data" / "motion.lock")
        if lock is None:
            code, out["why"] = 1, drive_lock.BUSY
            return code
        m = pysoem.Master()
        try:
            ecat.open_adapter(m)
        except Exception as e:  # QA 12-07: 어댑터를 못 열면 기록도 1 로
            code, out["why"] = 1, f"어댑터 못 엶 {type(e).__name__}: {e}"
            return code
        try:
            n = m.config_init()
            out["slaves"] = n
            if n != 1:
                code, out["why"] = 2, f"슬레이브 수 {n}"
                return code
            s = m.slaves[0]
            out["slave"] = {"name": s.name, "man": f"0x{s.man:04X}", "id": f"0x{s.id:08X}", "rev": f"0x{s.rev:08X}"}
            if (s.name, s.man, s.id) != ecat.IDENTITY:
                code, out["why"] = 2, "기록과 다른 장비"
                return code
            got = m.state_check(pysoem.PREOP_STATE, 2_000_000)
            if got != pysoem.PREOP_STATE:
                code, out["why"] = 2, f"PRE-OP 에 못 감 (상태 {got})"
                return code
            for index, sub, name in READS:
                key = f"0x{index:04X}:{sub:02X} {name}"
                try:
                    raw = s.sdo_read(index, sub)
                    out["reads"][key] = (f"{int.from_bytes(raw[:2], 'little')} (0x{int.from_bytes(raw[:2], 'little'):04X})" if index in INT_READS
                                         else _text(raw)) + f"  (raw {raw.hex()})"
                except Exception as e:  # SdoError · Emergency · WkcError — 읽기 실패는 적기만
                    out["reads"][key] = f"읽기 실패 {type(e).__name__}: {e}"
            code = 0 if not str(out["reads"].get("0x4D29:00 over load factor 0.1%", "")).startswith("읽기 실패") else 3
            return code
        finally:
            out["closed"] = ecat.shut(m)
    finally:
        held.release()
        out["exit"] = code
        line = json.dumps(out, ensure_ascii=False)
        print(line)
        try:
            (BENCH / "data" / f"drive_overload_{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(line, encoding="utf-8")
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
