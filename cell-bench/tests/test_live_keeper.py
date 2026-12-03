"""늘 켜진 기록기(tools/live_keeper.py) · live_tap 포트 다시 시도 · qc_live 배치 밖 셀 — 장비 없이 본다."""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import live_keeper as K  # noqa: E402
from cellbench import proc  # noqa: E402
from cellbench.cells import PortBusy  # noqa: E402
from motionbench import qc_live  # noqa: E402
from test_cell_live_view import pkt  # noqa: E402


class FakeTap:
    """LiveTap 대신 — 포트를 쥐지 않고, qc 에 패킷만 먹인다."""
    def __init__(self, qc):
        self.qc, self.done, self.started, self.stopped = qc, threading.Event(), False, False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True
        self.done.set()


def test_lock_held_reads_without_taking_the_lock(tmp_path):
    """다른 프로세스가 쥔 동안만 True — 보는 쪽은 잠금을 쥐지 않으므로 쥔 쪽이 끝나면 바로 다시 잡힌다."""
    lk = tmp_path / "qc_loop.lock"
    assert K.lock_held(lk) is False                                   # 파일 없음
    child = subprocess.Popen([sys.executable, "-X", "utf8", "-c",
                              f"import sys,time;sys.path.insert(0,r'{ROOT}');from cellbench import proc;from pathlib import Path;"
                              f"l=proc.acquire_lock(Path(r'{lk}'));print('ok',flush=True);sys.stdin.readline()"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert child.stdout.readline().strip() == "ok"
        assert K.lock_held(lk) is True
    finally:
        child.communicate("\n", timeout=10)
    assert K.lock_held(lk) is False
    assert proc.acquire_lock(lk) is not None                          # 보기만 했으니 잡을 수 있다


def test_keeper_yields_on_lock_and_takes_back(tmp_path, monkeypatch):
    lk, qf = tmp_path / "qc_loop.lock", tmp_path / "qc_now.json"
    taps = []
    k = K.Keeper("Y", 5.0, lock=lk, qc_file=qf, request=tmp_path / "req", make_tap=lambda qc: taps.append(FakeTap(qc)) or taps[-1])
    assert k.step(1000.0) == "hold" and taps[0].started
    taps[0].qc.feed(pkt(10781, 25, 3), 1001.0)                         # 배치표 밖 셀
    taps[0].qc.feed(pkt(10677, 38, 13), 1001.0)
    assert k.step(1002.5) == "hold"
    fr = json.loads(qf.read_text(encoding="utf-8"))
    assert fr["step"]["key"] == "watch" and fr["watch"] is True and fr["test"] is None
    assert fr["cells"]["10781"]["cn0"] == 25 and fr["cells"]["10781"]["dock"] is None and fr["cells"]["10677"]["cn0"] == 38
    assert "layout_source" not in fr["conditions"]                    # 자리를 주장하지 않는다(--claim-layout 없음)
    monkeypatch.setattr(K, "lock_held", lambda p: True)               # 회차 시작
    assert k.step(1003.0) == "hold" and k.step(1003.2) == "yield" and taps[0].stopped and k.tap is None   # 두 번 이어 보여야
    monkeypatch.setattr(K, "lock_held", lambda p: False)              # 회차 끝
    assert k.step(1004.0) == "hold" and len(taps) == 2 and taps[1].started


def test_keeper_retries_when_someone_else_holds_the_port(tmp_path):
    calls = {"n": 0}

    def busy(qc):
        calls["n"] += 1
        raise PortBusy("UDP 60222 를 이미 다른 프로그램이 쓰고 있다")
    k = K.Keeper("Y", 5.0, lock=tmp_path / "l", qc_file=tmp_path / "q.json", request=tmp_path / "req", make_tap=busy)
    assert k.step(100.0) == "busy" and k.step(103.0) == "busy" and calls["n"] == 1   # 5초마다만 다시
    assert k.step(105.1) == "busy" and calls["n"] == 2
    assert not (tmp_path / "q.json").exists()                          # 쥐지 못했으면 qc_now 를 쓰지 않는다


def test_claim_layout_marks_last_run_source():
    qc = qc_live.QcLive(qc_live.layout("Y"), 0.0)
    fr = K.watch_frame(qc, 1.0, "Y")
    assert fr["conditions"]["layout_source"] == {"from": "last_run", "name": "Y", "at": None}


def test_bind_waits_for_the_port_then_gives_up():
    """실행기 쪽 공용 함수(cellbench.cells.bind_live_udp) — 늘 켜진 기록기가 포트를 놓을 때까지 기다린다."""
    import socket
    from cellbench.cells import bind_live_udp
    hold = bind_live_udp(0)                                          # 빈 포트 하나를 독점으로 쥔다(늘 켜진 기록기 역할)
    port = hold.getsockname()[1]
    threading.Timer(0.4, hold.close).start()                         # 0.4초 뒤 놓는다
    s = bind_live_udp(port, wait=5, every=0.1)
    assert s.getsockname()[1] == port
    with pytest.raises(PortBusy):                                    # 아무도 놓지 않으면 wait 뒤 PortBusy
        bind_live_udp(port, wait=0.3, every=0.1)
    s.close()
    with pytest.raises(PortBusy):
        x = bind_live_udp(port)
        try:
            bind_live_udp(port)                                      # 기다림 0(기본) — 바로 PortBusy(등록 화면 · 기록기)
        finally:
            x.close()
    assert isinstance(socket.socket, type)


def test_keeper_keeps_raw_and_prunes_only_its_own_files(tmp_path):
    raw = tmp_path / "live_raw"
    raw.mkdir()
    old_k, old_run, new_k = raw / "20261201-000000_keep.bin", raw / "20261201-000000.bin", raw / "20261203-000000_keep.bin"
    for f in (old_k, old_run, new_k):
        f.write_bytes(b"x")
    import os
    for f in (old_k, old_run):
        os.utime(f, (1, 1))                                          # 아주 오래된 파일
    k = K.Keeper("Y", 5.0, lock=tmp_path / "l", qc_file=tmp_path / "q.json", raw=raw, keep_hours=24, request=tmp_path / "req")
    p = k._raw_path()
    assert p.parent == raw and p.name.endswith("_keep.bin")
    assert not old_k.exists() and old_run.exists() and new_k.exists()   # 실행기 파일은 지우지 않는다


def test_qc_live_keeps_cells_to_the_layout_and_carries_stray_values_apart():
    """실행기가 세는 cells 는 배치 셀 그대로(Red 12-03 ①), 배치 밖 셀 값은 stray_values 에만 — 화면 · 기록기 파일만 읽는다."""
    qc = qc_live.QcLive(qc_live.layout("Y"), 0.0)
    qc.feed(pkt(10781, 25, 3), 1.0)
    fr = qc.frame(2.0)
    assert fr["stray_cells"] == [10781] and "10781" not in fr["cells"] and len(fr["cells"]) == 24
    assert fr["stray_values"]["10781"]["cn0"] == 25 and fr["stray_values"]["10781"]["sats"] == 3
    assert K.watch_frame(qc, 2.0)["cells"]["10781"]["dock"] is None          # 기록기 파일에는 더한다


def test_live_source_prefers_a_running_test_then_the_keeper(tmp_path):
    from cellbench.control import live_source
    qc, w = tmp_path / "qc_now.json", tmp_path / "watch_now.json"
    assert live_source(tmp_path) == qc                                   # 둘 다 없음 — 예전대로
    w.write_text("{}", encoding="utf-8")
    assert live_source(tmp_path) == w                                    # 시험 없음 · 기록기 살아 있음
    qc.write_text(json.dumps({"step": {"key": "idle", "index": None}}), encoding="utf-8")
    assert live_source(tmp_path) == w                                    # 실행기가 끝나며 idle 을 남겨도
    qc.write_text(json.dumps({"step": {"key": "A0", "index": 0}}), encoding="utf-8")
    assert live_source(tmp_path) == qc                                   # 시험 중이면 늘 qc_now
    qc.write_text(json.dumps({"step": {"key": "idle", "index": None}}), encoding="utf-8")
    import os
    os.utime(w, (1, 1))
    assert live_source(tmp_path) == qc                                   # 기록기 파일이 30초 넘게 묵으면 쓰지 않는다


def test_keeper_ignores_a_one_tick_lock_and_removes_its_file_on_yield(tmp_path, monkeypatch):
    qf = tmp_path / "watch_now.json"
    taps = []
    k = K.Keeper("Y", 5.0, lock=tmp_path / "l", qc_file=qf, request=tmp_path / "req",
                 make_tap=lambda qc: taps.append(FakeTap(qc)) or taps[-1])
    assert k.step(1000.0) == "hold" and k.step(1002.5) == "hold" and qf.exists()
    seq = iter([True, False])                                            # 충전 유지가 한 틱만 쥠
    monkeypatch.setattr(K, "lock_held", lambda p: next(seq, False))
    assert k.step(1002.7) == "hold" and k.step(1002.9) == "hold" and not taps[0].stopped
    monkeypatch.setattr(K, "lock_held", lambda p: True)                  # 회차 — 두 번 이어 보임
    assert k.step(1003.0) == "hold" and k.step(1003.2) == "yield" and taps[0].stopped and not qf.exists()



def test_keeper_frees_space_from_oldest_keep_files(tmp_path):
    raw = tmp_path / "live_raw"
    raw.mkdir()
    fs = [raw / f"2026120{d}-000000_keep.bin" for d in (1, 2, 3)] + [raw / "20261201-000000.bin"]
    for f in fs:
        f.write_bytes(b"x")
    k = K.Keeper("Y", 5.0, lock=tmp_path / "l", qc_file=tmp_path / "q.json", raw=raw, keep_hours=24, request=tmp_path / "req")
    free = iter([10.0, 15.0, 25.0])                                  # 20 GB 아래 두 번 → 오래된 _keep 두 개
    gone = k._prune(free_gb=lambda: next(free, 25.0))
    assert [g.name for g in gone] == ["20261201-000000_keep.bin", "20261202-000000_keep.bin"]
    assert fs[2].exists() and fs[3].exists()                         # 가장 새 _keep · 실행기 파일은 남음


def test_keeper_yields_to_a_port_request_without_the_lock(tmp_path, monkeypatch):
    """잠금 없이 포트를 여는 실행기(QA 반려 12-03) — bind_live_udp 가 남긴 표지를 보면 포트를 놓고 60초 동안 다시 쥐지 않는다."""
    import os
    req = tmp_path / "req"
    taps = []
    k = K.Keeper("Y", 5.0, lock=tmp_path / "l", qc_file=tmp_path / "q.json", request=req,
                 make_tap=lambda qc: taps.append(FakeTap(qc)) or taps[-1])
    assert k.step(1000.0) == "hold"
    req.write_text("4242 1000.5", encoding="utf-8")
    os.utime(req, (2000, 2000))                                      # 새 표지
    assert k.step(1001.0) == "yield" and taps[0].stopped and k.tap is None
    assert k.step(1050.0) == "yield" and len(taps) == 1              # 60초 안에는 다시 쥐지 않는다
    assert k.step(1061.5) == "hold" and len(taps) == 2               # 지나면 다시 쥔다
    assert k.step(1062.0) == "hold" and len(taps) == 2               # 같은 표지로는 다시 비키지 않는다


def test_waiting_bind_leaves_a_port_request(tmp_path, monkeypatch):
    from cellbench import cells
    req = tmp_path / "req"
    monkeypatch.setattr(cells, "PORT_REQUEST", req)
    hold = cells.bind_live_udp(0)
    port = hold.getsockname()[1]
    try:
        with pytest.raises(PortBusy):
            cells.bind_live_udp(port)                                # 기다리지 않으면 표지를 남기지 않는다
        assert not req.exists()
        with pytest.raises(PortBusy):
            cells.bind_live_udp(port, wait=0.2, every=0.05)          # 기다리면 처음 막힌 순간 표지
        assert req.read_text(encoding="utf-8").split()[0] == str(os.getpid())
    finally:
        hold.close()
