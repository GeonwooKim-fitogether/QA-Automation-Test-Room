"""레일 실시간 화면 정지 최소판 (motionbench/qc_live.py) — 장비 없이 돈다. 칸은 qc-protocol-v4 7-5 의 3 · 7-6."""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from cellbench import protocol as P  # noqa: E402
from motionbench import qc_live  # noqa: E402

COLS = [[10677, 11619], [10683, 10684]]


def _pkt(serial, fix=b"A", cn0=40, sats=10, battery=77, sog=12):
    d = bytearray(P.LIVE_LEN); d[:4] = P.HEADER; d[4] = P.MSG_LIVE
    struct.pack_into("<H", d, 11, serial)
    d[47], d[48], d[49], d[52] = fix[0], sats << 3, cn0, battery
    struct.pack_into("<H", d, P.GPS_SPEED_AT + 2 * (P.GPS_SPEED_N - 1), sog)   # 끝 칸 = 최신
    return bytes(d)


def test_frame_has_v4_fields_and_cell_values():
    q = qc_live.QcLive(COLS, 100.0)
    for t in (101.0, 101.5, 102.0):
        q.feed(_pkt(10677), t)
    q.feed(_pkt(11619, fix=b"N"), 102.0)
    q.feed(_pkt(65000), 102.0)                                             # 독에 없는 셀은 버린다
    f = q.frame(102.5)
    assert f["step"]["key"] == "A0" and f["step"]["scene_step"] == "still" and f["motor"]["state"] == "stopped"
    assert f["test"] == f["conditions"]["test"] == "GNSS-STATIC"                     # 기본은 GNSS-STATIC (정지)
    assert f["part"] == f["conditions"]["part"] == "A"                         # 결과판 호환 칸 — 결과판이 test 를 읽게 되면 지운다
    assert f["conditions"]["protocol"] == "v4" and f["grid"] == [[10677, 10683], [11619, 10684]]
    c = f["cells"]["10677"]
    assert (c["fix"], c["cn0"], c["sats"], c["battery"], c["sog_raw"], c["sog_err"]) == ("A", 40, 10, 77, 12, 12)
    assert c["packets_10s"] == 3 and c["age_s"] == 0.5 and c["fix_age_s"] == 1.5 and c["dock"] == {"col": 1, "row": 1}
    n = f["cells"]["11619"]
    assert n["fix"] == "N" and n["sog_raw"] is None and n["fix_age_s"] is None   # 고정 없으면 속도를 싣지 않는다
    assert f["cells"]["10683"]["age_s"] is None and f["cells"]["65000"]["dock"] is None   # 배치표 밖 셀도 값을 싣는다(12-03 '모든 셀')
    json.dumps(f, allow_nan=False)                                          # NaN · Infinity 없음 (7-6 의 6)


def test_moving_from_speed_history_and_no_value_is_null():
    """펌웨어는 IMU 가 움직임으로 볼 때만 속도 이력에 값을 싣는다 — 0 초과면 움직임. 0xFFFD 이상은 '값 없음'(속도도 움직임도 null)."""
    q = qc_live.QcLive(COLS, 100.0)
    q.feed(_pkt(10677, sog=300), 101.0)
    q.feed(_pkt(10683, sog=0), 101.0)
    q.feed(_pkt(11619, sog=0xFFFF), 101.0)
    f = q.frame(101.5)
    assert f["cells"]["10677"]["moving"] is True and f["cells"]["10683"]["moving"] is False
    nv = f["cells"]["11619"]
    assert nv["sog_raw"] is None and nv["sog_err"] is None and nv["moving"] is None


def test_idle_frame():
    f = qc_live.idle(5.0)
    assert f["step"] == {"key": "idle", "index": None}


def test_layout_reads_the_y_set():
    cols = qc_live.layout()
    assert len(cols) == 4 and all(len(c) == 6 for c in cols)


# ---------------------------------------------------------------- 모터 칸 (레일 위치 탭)

def test_to_left_mm_both_directions():
    doc = {"plus_end": 2_000_000, "minus_end": 100_000}
    assert qc_live.to_left_mm(1_850_000, doc, True) == 150.0          # + 가 왼쪽이면 plus_end 에서 거꾸로 잰다
    assert qc_live.to_left_mm(250_000, doc, False) == 150.0
    assert qc_live.to_left_mm(1, None, True) is None and qc_live.to_left_mm(1, doc, None) is None


def test_motor_frame_states():
    doc = {"plus_end": 2_000_000, "minus_end": 100_000}
    assert qc_live.motor_frame(None, 10.0)["state"] == "stopped"
    assert qc_live.motor_frame((8.0, 1_850_000, 100_000), 10.0, doc, True)["state"] == "stopped"   # 탭이 2초 조용 = 프로그램 안 돎
    m = qc_live.motor_frame((9.9, 1_850_000, 100_000), 10.0, doc, True)
    assert (m["state"], m["pos_mm"], m["v_mm_s"]) == ("moving", 150.0, -100.0)   # + 가 왼쪽: 드라이브 + 이동 = 왼쪽 끝으로 다가감
    assert qc_live.motor_frame((9.9, 250_000, 100_000), 10.0, doc, False)["v_mm_s"] == 100.0
    assert qc_live.motor_frame((9.9, 1_850_000, 500), 10.0, doc, True)["state"] == "holding"


def test_motor_tap_receives_udp_and_frame_for_rail_test():
    import socket
    import time as _t
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    tap = qc_live.MotorTap(port)
    tap.start()
    _t.sleep(0.2)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(qc_live.TAP.pack(_t.time(), 123_000, -250_000), ("127.0.0.1", port))
    for _ in range(20):
        if tap.last:
            break
        _t.sleep(0.05)
    tap.halt()
    assert tap.last and tap.last[1:] == (123_000, -250_000) and tap.error is None
    q = qc_live.QcLive(COLS, 100.0, tests=["IMU-MOVE", "IMU-FW"])
    f = q.frame(_t.time(), qc_live.motor_frame(tap.last, _t.time()))
    assert f["test"] == f["conditions"]["test"] == "IMU-MOVE · IMU-FW"
    assert f["part"] == "C" and f["step"]["key"] == "C0" and f["step"]["a_mm_s2"] is None   # 결과판 호환 — 레일 시험은 옛 'C'
    assert f["motor"]["state"] == "moving" and f["motor"]["v_mm_s"] == -250.0


def test_test_must_be_a_test_id():
    import pytest
    for bad in ("B", "A", "GNSS-9", ""):
        with pytest.raises(ValueError):
            qc_live.QcLive(COLS, 0.0, tests=bad)
    f = qc_live.QcLive(COLS, 0.0, tests="GNSS-MOVE").frame(1.0)
    assert f["test"] == "GNSS-MOVE" and f["part"] == "C"     # 장면 동기 운전도 실시간 화면에는 옛 'C' 로 띄워 왔다
    assert qc_live.QcLive(COLS, 0.0, tests="IMU-STATIC").frame(1.0)["part"] == "A"


# ---------------------------------------------------------------- 하늘 조건 (결과판이 시뮬레이터 · 중계기 · 실외를 다르게 그린다)

def test_sky_sets_repeater_and_scene():
    q = qc_live.QcLive(COLS, 0.0, sky="simulator", scene="S01-Static-GLE-8h", simulator={"model": "Racelogic LabSat 3 RLL03-1"})
    c = q.frame(1.0)["conditions"]
    assert (c["sky"], c["repeater"], c["scene"]["name"], c["simulator"]["model"]) == ("simulator", "off", "S01-Static-GLE-8h", "Racelogic LabSat 3 RLL03-1")
    assert qc_live.QcLive(COLS, 0.0, sky="repeater").frame(1.0)["conditions"]["repeater"] == "on"
    assert qc_live.QcLive(COLS, 0.0).frame(1.0)["conditions"]["sky"] == "미확인"


def test_sky_from_labsat_playing_not_playing_and_unreachable():
    class Playing:
        def status(self): return ("S01-Static-GLE-8h", 30)
        def type_info(self): return {"product": "RLL03-1", "serial": "00071272", "firmware": "01.09 build 1099"}
    class Idle:
        def status(self): return None
    class Broken:
        def status(self): raise ConnectionError("no wire")
    sky, scene, sim = qc_live.sky_from_labsat(Playing())
    assert (sky, scene, sim["serial"]) == ("simulator", "S01-Static-GLE-8h", "00071272")
    assert qc_live.sky_from_labsat(Idle()) == ("미확인", None, None)
    assert qc_live.sky_from_labsat(Broken()) == ("미확인", None, None)


def test_bad_sky_refused():
    import pytest
    with pytest.raises(ValueError):
        qc_live.QcLive(COLS, 0.0, sky="outside")


def test_layout_name_and_stray_cells_are_reported():
    """자리를 바꾼 배치 이름이 conditions 에 실리고, 배치에 없는 셀은 버리지 않고 stray_cells 로 알린다(2026-11-03 결과판 세션 지적)."""
    q = qc_live.QcLive(COLS, 100.0, set_name="Y", layout_name="Y-swap", site="outdoor")
    q.feed(_pkt(65000), 101.0)
    f = q.frame(101.5)
    assert f["conditions"]["layout"] == "Y-swap" and f["conditions"]["site"] == "outdoor"
    assert f["stray_cells"] == [65000] and f["cells"]["65000"]["dock"] is None          # 번호와 함께 값도(12-03)
    assert q.frame(120.0)["stray_cells"] == []                              # 10초 넘게 안 들리면 뺀다
