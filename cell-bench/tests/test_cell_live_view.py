"""셀 실시간 화면(tools/cell_live_view.py) — 장비 없이, 박아 둔 라이브 패킷을 임시 live_raw 에 써서 본다."""
import json
import re
import struct
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import cell_live_view as V  # noqa: E402
from motionbench.live_tap import REC  # noqa: E402


def pkt(serial: int, cn0: int, sats: int, fix: bytes = b"A", pos: bool = True) -> bytes:
    """라이브 0x09 한 개(test_protocol_gps._pkt 와 같은 자리). pos=False 면 위도 · 경도 0(위치 없음)."""
    d = bytearray(1320); d[:4] = b"FITO"; d[4] = 0x09
    struct.pack_into("<H", d, 11, serial); struct.pack_into("<b", d, 50, -45); d[51] = 72; d[52] = 98; d[53] = 4
    d[47] = fix[0]; d[48] = sats << 3; d[49] = cn0; d[55] = 0b1011
    if pos:
        struct.pack_into("<qq", d, 21, 37 * 10**10 + 30 * 10**8, 127 * 10**10 + 15 * 10**8)
    return bytes(d)


def rec(t: float, d: bytes) -> bytes:
    return REC.pack(int(t * 1e6), len(d)) + d


def root_with(tmp: Path) -> Path:
    (tmp / "data" / "live_raw").mkdir(parents=True)
    return tmp


def test_reads_every_cell_and_moves_within_seconds(tmp_path):
    """독 · 기준 셀 · 등록부 밖 셀(10781)이 모두 나오고, 같은 셀의 값이 바뀌면 다음 읽기에 바로 바뀐다."""
    root = root_with(tmp_path)
    f = root / "data" / "live_raw" / "20261203-100000.bin"
    now = time.time()
    f.write_bytes(b"".join(rec(now - 1, pkt(s, c, 13)) for s, c in [(10679, 38), (10686, 36), (10781, 20)]))
    cells = V.Cells()
    fol = V.Follower(cells, root / "data" / "live_raw", root)
    fol.step()
    snap = cells.snapshot(seats={10679: "1행 6칸"})
    by = {c["serial"]: c for c in snap["cells"]}
    assert set(by) == {10679, 10686, 10781} | set(V.REFS)               # 안 들어온 기준 셀도 카드가 있다
    assert by[11620]["age"] is None and by[11620]["name"] == "R2" and snap["cells"][-1]["age"] is None
    assert by[10679]["cn0"] == 38 and by[10679]["sats"] == 13 and by[10679]["seat"] == "1행 6칸"
    assert by[10686]["name"] == "R1" and by[10781]["seat"] is None
    with f.open("ab") as fh:                                   # 셀을 옮김 — 값이 떨어짐
        fh.write(rec(time.time(), pkt(10679, 31, 9)))
    fol.step()
    by = {c["serial"]: c for c in cells.snapshot()["cells"]}
    assert by[10679]["cn0"] == 31 and by[10679]["sats"] == 9


def test_no_position_shows_no_cn0_and_sorts_first(tmp_path):
    root = root_with(tmp_path)
    now = time.time()
    (root / "data" / "live_raw" / "a.bin").write_bytes(
        rec(now, pkt(10700, 40, 12)) + rec(now, pkt(10781, 25, 3, fix=b"N", pos=False)) + rec(now, pkt(10697, 45, 12)))
    cells = V.Cells()
    V.Follower(cells, root / "data" / "live_raw", root).step()
    out = [c for c in cells.snapshot()["cells"] if c["age"] is not None]
    assert out[0]["name"] == "R7"                           # R5 ~ R8 은 맨 앞 고정(사용자 12-02)
    assert out[1]["serial"] == 10781 and out[1]["cn0"] is None and out[1]["fixed"] is False   # 위치 없음이 그다음(안 좋은 순)


def test_reader_survives_deleted_and_corrupt_files(tmp_path):
    """원본이 지워지거나 깨진 바이트가 끼어도 읽기 줄기는 살아 있고, 다음 파일로 이어 간다(재부팅 · 되감기 때 기록기가 파일을 바꿈)."""
    root = root_with(tmp_path)
    raw = root / "data" / "live_raw"
    now = time.time()
    a = raw / "20261203-100000.bin"
    a.write_bytes(rec(now, pkt(10679, 38, 13)) + b"\xff" * 37 + rec(now, pkt(10680, 37, 13)))
    cells = V.Cells()
    fol = V.Follower(cells, raw, root)
    fol.step()
    heard = lambda: {c["serial"] for c in cells.snapshot()["cells"] if c["age"] is not None}
    assert heard() == {10679, 10680}                             # 깨진 37바이트를 건너뜀
    fol.fh.close()                                               # 읽던 파일이 사라짐(Windows 에서 지울 수 있게 먼저 닫음)
    a.unlink()
    fol.step()                                                   # 닫힌 파일 · 빈 폴더 — 오류를 삼키고 살아 있음
    (raw / "20261203-104200.bin").write_bytes(rec(time.time(), pkt(10681, 36, 12)))
    fol.step()
    assert 10681 in {c["serial"] for c in cells.snapshot()["cells"]}
    assert cells.snapshot()["file"] == "20261203-104200.bin" and cells.snapshot()["read_err"] == ""


def test_reader_thread_keeps_running_after_errors(tmp_path, monkeypatch):
    root = root_with(tmp_path)
    cells = V.Cells()
    fol = V.Follower(cells, root / "data" / "live_raw", root)
    calls = {"n": 0}
    real = fol.step.__func__

    def flaky(self):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise_in = Path.glob
            monkeypatch.setattr(Path, "glob", lambda *a, **k: (_ for _ in ()).throw(PermissionError("잠김")))
            real(self)
            monkeypatch.setattr(Path, "glob", raise_in)
        else:
            real(self)
    monkeypatch.setattr(V.Follower, "step", flaky)
    stop = threading.Event()
    th = threading.Thread(target=fol.run, args=(stop, 0.02), daemon=True)
    th.start()
    try:
        time.sleep(0.3)
        assert th.is_alive() and calls["n"] > 3                  # 오류 세 번 뒤에도 계속 돈다
        assert cells.snapshot()["read_err"] == ""                # 오류가 풀리면 화면의 오류 줄도 사라진다
    finally:
        stop.set()
        th.join(2)


def test_phase_and_reboot_time_from_run_log():
    lines = ["16:00:00 S01 313분부터 재생", "16:01:10 원격 재부팅 16대 · 측정 복귀"]
    assert V.phase_of(lines) == {"state": "acquire", "since": "16:00:00"}
    assert V.phase_of(lines + ["16:03:00 감쇠 18 dB 기록 중"]) is None
    assert V.phase_of(lines + ["18:41:00 정한 시간 끝"]) == {"state": "end", "since": "18:41:00"}
    now = time.mktime((2026, 12, 3, 16, 5, 0, 0, 0, -1))
    assert V.ref_of(lines, now) == time.mktime((2026, 12, 3, 16, 1, 10, 0, 0, -1))


def test_seats_from_file_then_layout(tmp_path):
    lay = tmp_path / "dock_layout.json"
    lay.write_text(json.dumps({"Y": {"columns": [[10677, 11619], [10683, 10684]]}}), encoding="utf-8")
    seats, src = V.seats_from(None, "Y", lay)
    assert seats == {10677: "1행 1칸", 11619: "1행 2칸", 10683: "2행 1칸", 10684: "2행 2칸"} and src == "배치 Y"
    sf = tmp_path / "seats.json"
    sf.write_text(json.dumps({"_note": "x", "10679": "1행 6칸"}, ensure_ascii=False), encoding="utf-8")
    assert V.seats_from(sf, "Y", lay) == ({10679: "1행 6칸"}, "자리표 seats.json")
    assert V.seats_from(None, None, lay) == ({}, "자리 미확인")


def test_page_marks_exploratory_and_uses_agreed_words():
    p = V.PAGE
    assert "탐색값 · QA 전" in p and "C/N0(dB-Hz)" in p and "기준 셀 R1 ~ R4" in p and "재부팅 중" in p and "기록기 꺼짐" in p
    assert "신호 세기" not in p and "dBHz" not in p and not re.search(r"(?<!dB-)Hz", p) and "—" not in p


def test_server_answers_and_survives_a_bad_request(tmp_path):
    root = root_with(tmp_path)
    (root / "motionbench").mkdir()
    (root / "data" / "live_raw" / "a.bin").write_bytes(rec(time.time(), pkt(10679, 38, 13)))
    cells = V.Cells()
    V.Follower(cells, root / "data" / "live_raw", root).step()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), V.make_handler(cells, root, root / "data" / "none.json", None))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        d = json.loads(urllib.request.urlopen(base + "/data", timeout=5).read())
        assert 10679 in {c["serial"] for c in d["cells"] if c["age"] is not None} and d["seat_src"] == "자리 미확인"
        cells.last[1] = {"t": "망가진 값"}                      # 요청 하나가 실패해도
        try:
            urllib.request.urlopen(base + "/data", timeout=5)
        except Exception:
            pass
        del cells.last[1]
        assert json.loads(urllib.request.urlopen(base + "/data", timeout=5).read())["cells"]   # 서버는 계속 답한다
        assert "탐색값 · QA 전" in urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
    finally:
        srv.shutdown()


def test_start_backfills_recent_earlier_files(tmp_path):
    """되감기마다 기록 파일이 바뀐다 — 처음 켤 때 지난 5분 안의 앞 파일에서 들어온 셀도 보인다."""
    root = root_with(tmp_path)
    raw = root / "data" / "live_raw"
    now = time.time()
    (raw / "20261203-101452.bin").write_bytes(rec(now - 30, pkt(10686, 37, 12)))
    (raw / "20261203-101655.bin").write_bytes(rec(now, pkt(10679, 38, 13)))
    cells = V.Cells()
    V.Follower(cells, raw, root).step()
    by = {c["serial"]: c for c in cells.snapshot()["cells"]}
    assert by[10686]["age"] is not None and by[10686]["cn0_60"] == 37 and by[10679]["cn0"] == 38
    assert cells.snapshot()["file"] == "20261203-101655.bin"
