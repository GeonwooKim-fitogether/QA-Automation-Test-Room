"""공용 길목 확인(qc_round.reboot) — 셀 · 라이브 포트 없이 가짜 상태 응답으로 본다(2026-11-30).
따로 짠 측정 스크립트가 실행기의 저장량 확인을 건너뛰어 셀 저장이 가득 찬 일이 세 번째였다. 측정 스크립트는 모두 LabSat 재생 · 레일 이동 전에
reboot 를 부르므로, 여기서 (1) 배치 대수를 적지 않았거나 (2) 돌아온 셀이 모자라거나 (3) 저장 120 MB 이상인 셀이 있으면 멈춘다."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import qc_round as Q  # noqa: E402
import rail_cells as RC  # noqa: E402
from cellbench import cells as C  # noqa: E402
from cellbench.cells import CellResult  # noqa: E402

MB = 1048576


@pytest.fixture
def rig(monkeypatch):
    """가짜 셀 — state['mb'] 의 셀은 실시간 데이터가 들어오고, state['stuck'] 셀은 측정으로 돌아오지 않는다."""
    state = {"mb": {}, "stuck": set(), "asked": []}

    class FakeLive:
        def __init__(self, cfg): pass
        def start(self): pass
        def stop(self): pass
        def alive(self, within_s: float = 5.0): return sorted(state["mb"])
        def snapshot(self): return {s: None for s in state["mb"]}

    class FakeLink:
        def __init__(self, cfg, lv, log=None): pass

        def status(self, serials):
            state["asked"].append(sorted(serials))
            return {s: CellResult(s, "ip", size=None if state["mb"][s] is None else int(state["mb"][s] * MB),
                                  resume_s=None if s in state["stuck"] else 19.0) for s in serials}

    monkeypatch.setattr(C, "LiveListener", FakeLive)
    monkeypatch.setattr(C, "CellLink", FakeLink)
    monkeypatch.setattr(Q.time, "sleep", lambda s: None)
    return state


def test_no_expect_stops_before_asking_any_cell(rig):
    rig["mb"] = {10679: 10.0}
    with pytest.raises(SystemExit, match="expect"):
        Q.reboot([10679], lambda m: None)
    assert rig["asked"] == []                                         # 셀에 묻기 전에 멈춘다


def test_fewer_cells_back_than_the_layout_stops(rig):
    rig["mb"] = {s: 10.0 for s in (10679, 10680, 10681)}             # 배치 16대 중 3대만 실시간 데이터가 들어온다(나머지는 끊김)
    log = []
    with pytest.raises(SystemExit, match="3대 < 배치 16대"):
        Q.reboot(sorted(rig["mb"]), log.append, expect=16)
    assert any("full_cells_clear.py" in m for m in log)


def test_cell_that_does_not_resume_counts_as_missing(rig):
    rig["mb"] = {10679: 10.0, 10680: 10.0}
    rig["stuck"] = {10680}
    with pytest.raises(SystemExit, match=r"안 돌아온 셀 \[10680\]"):
        Q.reboot([10679, 10680], lambda m: None, expect=2)


def test_cell_over_warn_mb_stops(rig):
    rig["mb"] = {10679: 10.0, 10680: RC.WARN_MB + 1}
    with pytest.raises(SystemExit, match="10680"):
        Q.reboot([10679, 10680], lambda m: None, expect=2)


def test_no_delete_firmware_does_not_stop(rig, monkeypatch):
    monkeypatch.setattr(RC, "NO_DELETE", {10680})
    rig["mb"] = {10679: 10.0, 10680: 300.0}
    assert set(Q.reboot([10679, 10680], lambda m: None, expect=2)) == {10679, 10680}


def test_recovery_reboot_inside_a_runner_skips_both_checks(rig):
    rig["mb"] = {10679: 300.0}
    rig["stuck"] = {10679}
    assert set(Q.reboot([10679], lambda m: None, expect=None, storage_check=False)) == {10679}


def test_enough_cells_back_and_small_storage_passes(rig):
    rig["mb"] = {s: 10.0 for s in range(10679, 10695)}
    assert len(Q.reboot(sorted(rig["mb"]), lambda m: None, expect=16)) == 16
