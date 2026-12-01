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
