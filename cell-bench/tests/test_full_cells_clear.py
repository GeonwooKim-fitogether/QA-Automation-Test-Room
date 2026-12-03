"""가득 찬 셀 비우기 도구(tools/qc_tests/full_cells_clear.py) — 셀 없이 지우기 판단 · 기기 이름 읽기 · 인자 확인만 본다(2026-11-30)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "qc_tests"))
import full_cells_clear as F  # noqa: E402
from cellbench import protocol as P  # noqa: E402


def name_frame(serial: int) -> bytes:
    """셀 기록 속 기기 이름 프레임(FITO 0x07 · 길이 · 글자 · XOR)."""
    body = f"CLBY4B-{serial}".encode()
    head = b"FITO\x07" + bytes([len(body)])
    x = 0
    for b in head[4:] + body:
        x ^= b
    return head + body + bytes([x])


def hello(serial: int) -> bytes:
    d = bytearray(P.HELLO_LEN)
    d[:4], d[4], d[5] = P.HEADER, P.MSG_WAKE, 39
    d[6:8] = serial.to_bytes(2, "big")
    d[10:16] = b"CLBY4B"
    d[16], d[17] = 0, 99
    d[-1] = sum(d[:-1]) % 256
    return bytes(d)


def full_download(serial: int, **kw) -> dict:
    return {"hello": P.parse_hello(hello(serial)), "ended": True, "bad": 0, "got": 100, "size": 100,
            "names": {str(serial): 3}} | kw


def test_names_counts_only_checksummed_frames():
    data = b"junk" + name_frame(10679) * 2 + b"CLBY4B-12345 noise"
    assert dict(F.names_in(data)) == {10679: 2}


def test_parse_hello_reads_the_serial_from_a_real_shaped_greeting():
    assert P.parse_hello(hello(10681))["serial"] == 10681


def test_complete_download_of_a_target_is_deleted():
    assert F.delete_ok(full_download(10679), {10679}, True) == (10679, None)


def test_hello_and_file_name_must_agree():
    r = full_download(10679, names={"10680": 5})
    assert "다름" in F.delete_ok(r, {10679, 10680}, True)[1]


def test_incomplete_download_is_not_deleted():
    assert "끝 표지" in F.delete_ok(full_download(10679, ended=False), {10679}, True)[1]
    assert "모자람" in F.delete_ok(full_download(10679, got=50), {10679}, True)[1]


def test_without_hello_the_file_name_decides():
    r = full_download(10679, hello={})
    assert F.delete_ok(r, {10679}, True) == (10679, None)


def test_no_extract_needs_the_hello_serial_and_a_target():
    assert F.delete_ok({"hello": {}}, {10679}, False)[1].startswith("인사말에서")
    assert F.delete_ok({"hello": {"serial": 10680}}, {10679}, False)[1] == "셀 10680 은 대상이 아님"
    assert F.delete_ok({"hello": {"serial": 10679}}, {10679}, False) == (10679, None)


def test_no_extract_without_approval_stops_before_opening_the_port(tmp_path):
    with pytest.raises(SystemExit, match="--approved"):
        F.main(["192.168.1.113", "--targets", "10679", "--no-extract", "--out", str(tmp_path)])


def test_targets_are_required():
    with pytest.raises(SystemExit):
        F.main(["192.168.1.113"])
