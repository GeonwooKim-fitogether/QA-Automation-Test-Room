"""레일 절대 위치 이동(run_rail.goto_retry) — 드라이브 없이 가짜 한 번 이동으로 본다(2026-11-30).
11-30 19:25 goto 900 mm 시작이 'ConfigMapError: [PacketError(1, 1)]' 로 멈췄고 바로 뒤 scan 은 정상이었다. 따로 짠 측정 스크립트는
다시 띄우지 않아 그대로 섰다. 통신 오류면 다시 띄우고, 주기 지연 · 입회 · 추종 오차 같은 안전 정지는 다시 띄우지 않는다."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_rail as R  # noqa: E402


def fake(results):
    calls = []

    def once(mm, note, approved_by, log):
        calls.append(mm)
        log.write_text("기록", encoding="utf-8")
        return results[len(calls) - 1]
    return once, calls


def test_config_map_error_is_a_comm_error():
    assert R.comm_error("예외 ConfigMapError: [PacketError(1, 1)]")


def test_retries_config_map_error_then_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    once, calls = fake([(1, "예외 ConfigMapError: [PacketError(1, 1)]"), (0, "목표 도착")])
    log = []
    assert R.goto_retry(900, "시험", "시험", tmp_path, log.append, once=once) == (0, "목표 도착")
    assert calls == [900, 900]
    assert (tmp_path / "goto_900_fail1.log").exists()


def test_cycle_delay_quick_stop_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    once, calls = fake([(1, "주기 지연 51 ms — Quick stop")])
    assert R.goto_retry(900, "시험", "시험", tmp_path, lambda m: None, once=once)[0] == 1
    assert calls == [900]


def test_safety_stop_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    once, calls = fake([(1, "입회 표지 없음")])
    R.goto_retry(150, "시험", "시험", tmp_path, lambda m: None, once=once)
    assert calls == [150]


def test_gives_up_after_the_retry_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    once, calls = fake([(1, "SDO 0x6064:00 읽기 실패")] * 10)
    assert R.goto_retry(1650, "시험", "시험", tmp_path, lambda m: None, once=once)[0] == 1
    assert len(calls) == len(R.RETRY_WAIT_S) + 1
