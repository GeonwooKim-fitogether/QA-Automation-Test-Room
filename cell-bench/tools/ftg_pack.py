"""끝난 사이클의 셀 기록(FTG 원본 ftg_*.bin)을 같은 폴더의 .bin.xz 로 줄인다 — 감시자가 1시간마다 띄운다.

  python cell-bench/tools/ftg_pack.py               # data/ 와 data/set*/ 의 끝난 사이클 폴더를 모두
  python cell-bench/tools/ftg_pack.py --dry-run     # 무엇을 줄일지만 보여 준다
  --data 로 기록 폴더를 바꾼다(감시자는 설정의 data 폴더를 넘긴다).

왜: 셀 하나의 사이클 기록은 약 21 MB 이고 두 세트가 하루 약 3.9 GB 를 쌓는다. 2026-12-08 남은 공간이 6.6 GB 까지 줄었다.
xz(preset 6)로 약 18 % 로 준다(12-09 최근 기록 실측 — gzip 은 28 %, 파일 하나에 약 14초). gzip 이면 하루 약 1.1 GB 가 쌓여 500 사이클
(약 82일) 전에 디스크가 찬다. 무손실이고, 집계 도구(gauge_from_ftg · fg_cycles)는 .bin.xz 와 12-08 에 손으로 줄인 .bin.gz 를 그대로 읽으며
압축 중에 원본과 압축본이 함께 있거나 한쪽이 막 사라져도 다른 쪽을 읽는다.
- 대상: 세트 폴더(data/ · data/set<k>/)의 ftg/NNNN/ 안 ftg_<시리얼>_<시각>.bin 중 NNNN 이 그 세트 now.json 의 지금 사이클 − 1
  보다 작은 것. 지금 사이클(추출이 쓰는 곳)과 바로 앞 사이클은 두어, 결과판의 IC 집계(fg_follow, 10분마다)가 원본을 먼저 읽게 한다.
  ftg/pair/ 같은 다른 폴더와 now.json 이 없는 세트는 건드리지 않는다.
- 순서: <원본>.xz.tmp 에 쓰고 → 다시 풀어 길이 · sha256 이 원본과 같고 원본이 그사이 바뀌지 않았을 때만 .bin.xz 로 이름을 바꾸고
  원본을 지운다. 다르면 원본을 두고 .tmp 를 지운다. 원본을 다른 프로그램이 읽고 있어 못 지우면 둘 다 둔다(다음 실행이 다시 한다).
- 어느 세트든 추출(EXTRACT) 중이면 그 자리에서 끝낸다 — 다음 실행 때 잇는다. 남은 공간이 2 GB 아래여도 끝낸다(.tmp 를 쓸 자리).
- 하나만 돈다(data/ftg_pack.lock). 낮은 우선순위(Below normal + 백그라운드 I/O)로 돈다.
- 줄인 폴더 · 실패만 data/ftg_pack.log 에 한 줄씩 남긴다. 할 일이 없으면 아무것도 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cellbench import proc  # noqa: E402

NAME = re.compile(r"^ftg_\d+_\d{8}_\d{6}\.bin$")
LOG = "ftg_pack.log"
LOCK = "ftg_pack.lock"
KEEP = 2                       # 지금 사이클과 바로 앞 사이클은 그대로 둔다
PRESET = 6                     # xz 압축 단계 — 1 · 3 은 22~23 %, 6 은 18 % (12-09 실측)
MIN_FREE = 2 * 1024 ** 3
CHUNK = 1 << 20
MB = 1024 ** 2


def low_priority() -> None:
    """이 프로세스를 Below normal + 백그라운드 모드(디스크 · 메모리 우선순위도 낮춤)로 — 시험대 프로그램이 먼저다. Windows 만."""
    if sys.platform != "win32":
        return
    import ctypes
    k = ctypes.windll.kernel32
    h = k.GetCurrentProcess()
    k.SetPriorityClass(h, 0x00004000)   # BELOW_NORMAL_PRIORITY_CLASS
    k.SetPriorityClass(h, 0x00100000)   # PROCESS_MODE_BACKGROUND_BEGIN


def set_dirs(data: Path) -> list[Path]:
    """기록이 있는 세트 폴더 — data/ (세트 1) 와 data/set<k>/ 중 ftg/ 가 있는 것."""
    cands = [data] + sorted(p for p in data.glob("set[0-9]*") if p.is_dir() and p.name[3:].isdigit())
    return [d for d in cands if (d / "ftg").is_dir()]


def state(sd: Path, tries: int = 5) -> tuple[int | None, str | None]:
    """그 세트 now.json 의 (지금 사이클, 단계). 엔진이 20초마다 바꿔치기하므로 몇 번 다시 읽는다. 못 읽으면 (None, None)."""
    p = sd / "now.json"
    for i in range(tries):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return int(d.get("cycle") or 0), str(d.get("phase") or "")
        except FileNotFoundError:
            return None, None
        except (OSError, ValueError, TypeError):
            time.sleep(0.2)
    return None, None


def extracting(data: Path) -> bool:
    return any((state(sd)[1] or "").startswith("EXTRACT") for sd in set_dirs(data))


def targets(sd: Path, keep: int = KEEP) -> list[Path]:
    """줄일 사이클 폴더 — 원본 .bin 이 남아 있고, 번호가 지금 사이클 − (keep − 1) 보다 작은 것. 지금 사이클을 모르면 없음."""
    cur, _ = state(sd)
    if cur is None:
        return []
    out = []
    for p in sorted((sd / "ftg").glob("[0-9][0-9][0-9][0-9]")):
        if p.is_dir() and int(p.name) <= cur - keep and any(NAME.match(f.name) for f in p.iterdir()):
            out.append(p)
    return out


def _sha_len(fh) -> tuple[bytes, int]:
    h, n = hashlib.sha256(), 0
    while chunk := fh.read(CHUNK):
        h.update(chunk)
        n += len(chunk)
    return h.digest(), n


def pack_file(f: Path) -> tuple[str, int, int]:
    """원본 하나를 .bin.xz 로. (결과, 원본 크기, 압축 크기) — 결과는 ok · mismatch · locked(원본을 못 지워 둘 다 둠)."""
    xz = f.with_name(f.name + ".xz")
    tmp = f.with_name(f.name + ".xz.tmp")
    try:
        st = f.stat()
        h = hashlib.sha256()
        n = 0
        with open(f, "rb") as src, open(tmp, "wb") as raw:
            with lzma.LZMAFile(raw, "wb", preset=PRESET) as z:
                while chunk := src.read(CHUNK):
                    h.update(chunk)
                    n += len(chunk)
                    z.write(chunk)
            raw.flush()
            os.fsync(raw.fileno())
        with lzma.open(tmp, "rb") as z:
            h2, n2 = _sha_len(z)
        st2 = f.stat()
        if n != st.st_size or n2 != n or h2 != h.digest() or (st2.st_mtime, st2.st_size) != (st.st_mtime, st.st_size):
            tmp.unlink(missing_ok=True)
            return "mismatch", st.st_size, 0
        os.utime(tmp, (st.st_atime, st.st_mtime))
        os.replace(tmp, xz)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    after = xz.stat().st_size
    for i in range(5):
        try:
            f.unlink()
            return "ok", n, after
        except PermissionError:
            time.sleep(1 + i)
    return "locked", n, after


def run(data: Path, keep: int = KEEP, dry: bool = False, say=print, min_free: int = MIN_FREE) -> dict:
    """끝난 사이클 폴더를 오래된 것부터 줄인다. 폴더마다 추출 중 · 남은 공간을 먼저 본다. 결과 요약을 돌려준다."""
    tot = {"files": 0, "before": 0, "after": 0, "folders": [], "failed": [], "stop": None}
    for sd in set_dirs(data):
        tag = "세트 1" if sd == data else f"세트 {sd.name[3:]}"
        for folder in targets(sd, keep):
            files = sorted(f for f in folder.iterdir() if NAME.match(f.name))
            if dry:
                say(f"{tag} {folder.name}: {len(files)}개 {sum(f.stat().st_size for f in files) / MB:.0f} MB")
                continue
            if extracting(data):
                tot["stop"] = "추출 중 — 다음 실행 때 잇는다"
                return tot
            if shutil.disk_usage(data).free < min_free:
                tot["stop"] = "남은 공간 2 GB 미만"
                say(f"멈춤: 남은 공간 {shutil.disk_usage(data).free / 1024 ** 3:.2f} GB — .tmp 를 쓸 자리가 없다")
                return tot
            t0, b0, a0, n0 = time.time(), tot["before"], tot["after"], tot["files"]
            for f in files:
                try:
                    why, b, a = pack_file(f)
                except Exception as e:  # noqa: BLE001 — 한 파일의 실패로 나머지를 멈추지 않는다. 원본은 그대로다
                    why, b, a = f"{type(e).__name__}: {e}", 0, 0
                if why == "ok":
                    tot["files"] += 1
                    tot["before"] += b
                    tot["after"] += a
                else:
                    tot["failed"].append(f"{f.relative_to(data).as_posix()} — {why}")
                    say(f"원본 남김 ({'다른 프로그램이 읽는 중 — .bin · .xz 둘 다 둠' if why == 'locked' else why}): "
                        f"{f.relative_to(data).as_posix()}")
            tot["folders"].append(f"{tag} {folder.name}")
            say(f"{tag} {folder.name}: {tot['files'] - n0}개 {(tot['before'] - b0) / MB:.0f} MB → {(tot['after'] - a0) / MB:.0f} MB, "
                f"{time.time() - t0:.0f}초, 남은 공간 {shutil.disk_usage(data).free / 1024 ** 3:.1f} GB")
    return tot


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="끝난 사이클의 FTG 원본을 .bin.xz 로 줄인다")
    ap.add_argument("--data", default=str(ROOT / "data"), help="기록 폴더(기본 cell-bench/data)")
    ap.add_argument("--keep", type=int, default=KEEP, help="지금 사이클부터 이만큼은 그대로 둔다(기본 2 — 지금 · 바로 앞)")
    ap.add_argument("--dry-run", action="store_true", help="무엇을 줄일지만 보기")
    a = ap.parse_args(argv)
    proc.safe_stdio()
    data = Path(a.data)
    if a.dry_run:
        run(data, a.keep, dry=True)
        return 0
    lock = proc.acquire_lock(data / LOCK)
    if lock is None:
        return 0                        # 앞 실행이 아직 돈다 — 조용히 끝낸다
    low_priority()

    def say(msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        with open(data / LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        proc.console(line)

    tot = run(data, a.keep, say=say)
    if tot["files"] or tot["failed"]:
        say(f"끝 — {tot['files']}개 {tot['before'] / 1024 ** 3:.2f} GB → {tot['after'] / 1024 ** 3:.2f} GB, 원본 남김 {len(tot['failed'])}"
            + (f" · {tot['stop']}" if tot["stop"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
