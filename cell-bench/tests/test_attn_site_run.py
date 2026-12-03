"""자리별 · 감쇠별 측정 실행기(tools/qc_tests/attn_site_run.py) — 장비 없이 계획 · 평평함 판단 · 첫 단계 멈춤만 본다(2026-11-30)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "qc_tests"))
import attn_site_run as A  # noqa: E402


def test_first_position_measures_the_check_steps_first():
    p = A.plan([900, 150, 1650], [0, 6, 12, 18, 24, 31], [0, 18, 31])
    assert p[0] == (900, [0, 18, 31, 6, 12, 24])
    assert p[1] == (150, [0, 6, 12, 18, 24, 31]) and p[2][0] == 1650


def test_window_median_uses_only_fixed_live_samples():
    s = [{"t": 1, "cells": {"1": {"cn0": 40, "age_s": 1, "fix": "A"}, "2": {"cn0": 30, "age_s": 1, "fix": None},
                            "3": {"cn0": 44, "age_s": 20, "fix": "A"}}},
         {"t": 2, "cells": {"1": {"cn0": 42, "age_s": 1, "fix": "A"}}}]
    assert A.window_median(s, 0, 3) == (41, 1)


def test_flat_when_the_gap_is_small_or_missing():
    w = [{"pos_mm": 900, "attn_db": 0, "cn0_median": 46.5}, {"pos_mm": 900, "attn_db": 31, "cn0_median": 45.0}]
    assert A.flat(w, 900, 0, 31, 3.0) == (True, 1.5)
    w[1]["cn0_median"] = 30.0
    assert A.flat(w, 900, 0, 31, 3.0) == (False, 16.5)
    assert A.flat(w[:1], 900, 0, 31, 3.0) == (True, None)


def test_rig_problem_stops_before_touching_anything(tmp_path, monkeypatch):
    touched = []
    monkeypatch.setattr(A.Q, "record_dir", lambda test, tag="": tmp_path)
    monkeypatch.setattr(A.RR, "drive_ok", lambda: (False, "슬레이브 0"))
    monkeypatch.setattr(A.drive_lock, "take_round", lambda who: touched.append("lock"))
    monkeypatch.setattr(A.charge, "plug_set", lambda on, say: touched.append(("plug", on)))
    assert A.main(["--ref", "10683,10684"]) == 8
    assert touched == []
    assert "드라이브 점검 실패" in (tmp_path / "run.log").read_text(encoding="utf-8")


def test_silent_dock_cell_stops_before_reboot_and_labsat(tmp_path, monkeypatch):
    """독 셀 하나가 실시간 데이터를 안 보내면(저장 가득 참 등) 기준 셀만으로 돌지 않고 재부팅 · LabSat 전에 멈춘다(2026-12-01 QA 반려 ①)."""
    touched = []
    lay = A.Q.layout_columns("Y")
    silent = lay[0][3]
    live = {str(x): {"age_s": 1.0} for r in (0, 2) for x in lay[r] if x != silent} | {str(x): {"age_s": 1.0} for x in (10683, 10684, 10686, 11620)}
    monkeypatch.setattr(A.Q, "record_dir", lambda test, tag="": tmp_path)
    monkeypatch.setattr(A, "rig_ok", lambda run_min, say: None)
    monkeypatch.setattr(A.drive_lock, "take_round", lambda who: type("H", (), {"release": lambda self: touched.append("release")})())
    monkeypatch.setattr(A.charge, "plug_set", lambda on, say: touched.append(("plug", on)))
    monkeypatch.setattr(A.Q, "storage_ready", lambda layout, say: {"mb": {}})
    monkeypatch.setattr(A.Q, "start_tap", lambda test, minutes, log: "tap")
    monkeypatch.setattr(A.Q, "stop_tap", lambda tap: None)
    monkeypatch.setattr(A.Q, "qc_now", lambda: {"cells": live})
    monkeypatch.setattr(A.Q, "reboot", lambda *a, **k: touched.append("reboot"))
    monkeypatch.setattr(A, "LabSat", lambda: touched.append("labsat"))
    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    assert A.main(["--ref", "10683,10684,10686,11620"]) == 6
    assert "reboot" not in touched and "labsat" not in touched
    assert touched[-1] == "release" and ("plug", True) in touched
    assert "full_cells_clear.py" in (tmp_path / "run.log").read_text(encoding="utf-8")
