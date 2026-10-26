from pathlib import Path
import sys
import pytest

from rtutap.events import EventDecoder
from rtutap.frame import FrameAssembler


def test_decode_sim_dump_against_reference_decoder():
    fixture_path = Path(__file__).parent / "fixtures" / "core_sniff_100000kHz_115200.txt"
    assert fixture_path.exists()

    words = [int(line.strip(), 16) for line in fixture_path.read_text().splitlines() if line.strip()]

    # Import the testbench reference decoder
    repo_root = Path(__file__).resolve().parent.parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from tb.common.evdecode import decode_stream, frames_of

    ref_items, rest = decode_stream(words)
    assert rest is None
    ref_frames = frames_of(ref_items)

    # Decode with rtutap decoder + assembler
    ev_decoder = EventDecoder()
    assembler = FrameAssembler()
    our_frames = []

    for w in words:
        ev = ev_decoder.decode_word(w)
        our_frames.extend(assembler.feed_event(ev))

    assert len(our_frames) == len(ref_frames)

    for our, ref in zip(our_frames, ref_frames):
        assert our.data == ref.data
        assert our.sof_us == ref.sof.ts
        assert our.eof_us == ref.eof.ts
        assert our.crc_ok == ref.crc_ok
        assert our.is_tx == ref.own

