"""FTG 압축(tools/ftg_pack.py)과 감시자가 그것을 1시간마다 띄우는 배선(supervisor.ftg_pack). 장비 · 프로세스에는 닿지 않는다."""
import json
import lzma
import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fg_cycles  # noqa: E402
import ftg_pack  # noqa: E402
import gauge_from_ftg  # noqa: E402
from cellbench import supervisor as sup  # noqa: E402
from cellbench.config import Config  # noqa: E402
from test_fg_cycles import _ftg, st  # noqa: E402
from test_ftglog import _learned  # noqa: E402
from test_supervisor import T, World, eng, now_json, put  # noqa: E402


def cycle_dir(sd: Path, c: int, serials=(11733, 11734)) -> list[Path]:
    d = sd / "ftg" / f"{c:04d}"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for s in serials:
        f = d / f"ftg_{s}_20261208_1{c % 10}0000.bin"
        f.write_bytes(bytes(range(256)) * 400 + f"{s}-{c}".encode())
        out.append(f)
    return out


def set_now(sd: Path, cycle: int, phase: str = "DISCHARGE") -> None:
    (sd / "now.json").write_text(json.dumps({"cycle": cycle, "phase": phase}), encoding="utf-8")


def test_packs_finished_cycles_and_keeps_current_and_previous(tmp_path):
    raw = {c: cycle_dir(tmp_path, c) for c in (205, 206, 207, 208, 209)}
    for i, f in enumerate(f for fs in raw.values() for f in fs):
        os.utime(f, (T + i, T + i))
    before = {f: (f.read_bytes(), f.stat().st_mtime) for fs in raw.values() for f in fs}
    set_now(tmp_path, 209)
    tot = ftg_pack.run(tmp_path, say=lambda m: None)
    assert tot["folders"] == ["세트 1 0205", "세트 1 0206", "세트 1 0207"] and tot["files"] == 6 and not tot["failed"]
    for c in (205, 206, 207):
        for f in raw[c]:
            xz = f.with_name(f.name + ".xz")
            assert not f.exists() and lzma.decompress(xz.read_bytes()) == before[f][0]   # 원본과 똑같이 풀린다
            assert xz.stat().st_mtime == before[f][1]                                     # 시각도 원본 그대로
    for c in (208, 209):                                                               # 지금 · 바로 앞 사이클은 그대로
        assert all(f.exists() for f in raw[c]) and not list((tmp_path / "ftg" / f"{c:04d}").glob("*.xz"))
    assert not list(tmp_path.rglob("*.tmp"))


def test_both_ic_tools_count_the_same_after_packing(tmp_path):
    """줄이기 전과 뒤에 두 집계 도구(IC 학습 용량 · 방전 용량)가 같은 값을 낸다 — 진짜 셀 기록 형식으로."""
    d = tmp_path / "ftg" / "0100"
    d.mkdir(parents=True)
    (d / "ftg_11733_20261208_100000.bin").write_bytes(_learned(730))
    _ftg(d / "ftg_11734_20261208_100000.bin", st(300))
    set_now(tmp_path, 105)
    before = (gauge_from_ftg.scan_cycle(100, d, None), fg_cycles.scan_cycle(100, d))
    assert ftg_pack.run(tmp_path, say=lambda m: None)["files"] == 2 and not list(d.glob("*.bin"))
    assert (gauge_from_ftg.scan_cycle(100, d, None), fg_cycles.scan_cycle(100, d)) == before
    assert before[0] and before[1]


def test_second_set_folder_and_pair_folder(tmp_path):
    s2 = tmp_path / "set2"
    cycle_dir(s2, 190)
    pair = s2 / "ftg" / "pair"
    pair.mkdir(parents=True)
    (pair / "ftg_11594_20261208_100000.bin").write_bytes(b"x" * 1000)
    set_now(s2, 196)
    tot = ftg_pack.run(tmp_path, say=lambda m: None)
    assert tot["folders"] == ["세트 2 0190"]
    assert (pair / "ftg_11594_20261208_100000.bin").exists()                            # 짝 검증 기록은 건드리지 않는다


def test_set_without_now_json_is_left_alone(tmp_path):
    fs = cycle_dir(tmp_path, 10)
    assert ftg_pack.run(tmp_path, say=lambda m: None)["files"] == 0 and all(f.exists() for f in fs)


def test_stops_while_any_set_is_extracting(tmp_path):
    fs = cycle_dir(tmp_path, 100)
    set_now(tmp_path, 105)
    s2 = tmp_path / "set2"
    cycle_dir(s2, 50)
    set_now(s2, 60, "EXTRACT")
    tot = ftg_pack.run(tmp_path, say=lambda m: None)
    assert tot["files"] == 0 and "추출" in tot["stop"] and all(f.exists() for f in fs)


def test_stops_when_disk_is_nearly_full(tmp_path):
    fs = cycle_dir(tmp_path, 100)
    set_now(tmp_path, 105)
    tot = ftg_pack.run(tmp_path, say=lambda m: None, min_free=1 << 62)
    assert tot["files"] == 0 and "공간" in tot["stop"] and all(f.exists() for f in fs)


def test_mismatch_keeps_original(tmp_path, monkeypatch):
    fs = cycle_dir(tmp_path, 100)
    set_now(tmp_path, 105)
    monkeypatch.setattr(ftg_pack, "_sha_len", lambda fh: (b"different", 0))
    tot = ftg_pack.run(tmp_path, say=lambda m: None)
    assert tot["files"] == 0 and len(tot["failed"]) == 2 and all(f.exists() for f in fs)
    assert not list(tmp_path.rglob("*.xz")) and not list(tmp_path.rglob("*.tmp"))


def test_original_in_use_keeps_both_then_next_run_finishes(tmp_path, monkeypatch):
    fs = cycle_dir(tmp_path, 100)
    set_now(tmp_path, 105)
    real_unlink = Path.unlink
    monkeypatch.setattr(ftg_pack.time, "sleep", lambda s: None)
    monkeypatch.setattr(Path, "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("in use"))
                        if self.suffix == ".bin" else real_unlink(self, *a, **k))
    tot = ftg_pack.run(tmp_path, say=lambda m: None)
    assert tot["files"] == 0 and all(f.exists() and f.with_name(f.name + ".xz").exists() for f in fs)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    tot = ftg_pack.run(tmp_path, say=lambda m: None)                                   # 다음 실행이 원본을 지운다
    assert tot["files"] == 2 and not any(f.exists() for f in fs)


def test_dry_run_changes_nothing(tmp_path):
    fs = cycle_dir(tmp_path, 100)
    set_now(tmp_path, 105)
    lines = []
    ftg_pack.run(tmp_path, dry=True, say=lines.append)
    assert lines and all(f.exists() for f in fs) and not list(tmp_path.rglob("*.xz"))


def test_main_logs_only_when_something_was_packed(tmp_path):
    set_now(tmp_path, 105)
    assert ftg_pack.main(["--data", str(tmp_path)]) == 0
    assert not (tmp_path / ftg_pack.LOG).exists()                                      # 할 일이 없으면 쓰지 않는다
    cycle_dir(tmp_path, 100)
    assert ftg_pack.main(["--data", str(tmp_path)]) == 0
    log = (tmp_path / ftg_pack.LOG).read_text(encoding="utf-8")
    assert "세트 1 0100: 2개" in log and "끝 — 2개" in log


# ---- 감시자 배선 (⑨) ----

def run_once(tmp_path, w, spawned, t, dry=False, fail=False):
    def pack():
        if fail:
            raise OSError("python 없음")
        spawned.append(t)
        return 4242
    load = lambda path: Config(data_dir=str(tmp_path), target_cycles=4)
    logs = []
    sup.run_once(tmp_path, None, lambda c, d: replace(w.deps(), pack_ftg=pack), dry, lambda d, m: logs.append(m), now_t=t, load=load)
    return logs


def test_supervisor_spawns_packer_hourly_and_remembers_across_restarts(tmp_path):
    put(tmp_path, eng(exit="done", plug_on=True), now_json(4000, "DONE"), cycles=4)
    w, spawned = World(), []
    run_once(tmp_path, w, spawned, T)                       # 처음 점검에서 곧바로(배포 직후 밀린 것부터)
    run_once(tmp_path, w, spawned, T + 60)
    run_once(tmp_path, w, spawned, T + 3599)
    run_once(tmp_path, World(), spawned, T + 3600)          # 감시자가 다시 떠도 supervisor.json 의 memo 로 이어 받는다
    assert spawned == [T, T + 3600]
    st = json.loads((tmp_path / sup.STATE_FILE).read_text(encoding="utf-8"))
    assert st["memo"]["ftg_pack_t"] == T + 3600


def test_supervisor_dry_run_does_not_spawn_packer(tmp_path):
    put(tmp_path, eng(exit="done", plug_on=True), now_json(4000, "DONE"), cycles=4)
    spawned = []
    run_once(tmp_path, World(), spawned, T, dry=True)
    assert spawned == []


def test_supervisor_logs_spawn_failure_and_retries_next_hour(tmp_path):
    put(tmp_path, eng(exit="done", plug_on=True), now_json(4000, "DONE"), cycles=4)
    w = World()
    logs = run_once(tmp_path, w, [], T, fail=True)
    assert any("FTG 압축 도구를 띄우지 못함" in m for m in logs)
    assert not any("FTG" in m for m in run_once(tmp_path, w, [], T + 60, fail=True))   # 1분마다 되풀이하지 않는다
