"""Reference event decoder for the testbenches (docs/event_format.md). Pure Python, written independently of the RTL.

The real host decoder (host/, Phase 6) must decode the same simulation dumps; whether this decoder stays as a cross-check is decided then.
"""

TYPE_NAMES = {0: "INVALID", 1: "SOF", 2: "BYTE", 3: "EOF", 4: "OVERFLOW", 5: "TS_ROLLOVER", 6: "TX_DONE"}
MASK40 = (1 << 40) - 1


class Ev:
    def __init__(self, word):
        self.word = word
        self.type = word >> 60
        self.flags = (word >> 52) & 0xFF
        self.aux = (word >> 40) & 0xFFF
        self.ts = word & MASK40

    def __repr__(self):
        return f"{TYPE_NAMES.get(self.type, self.type)}(flags={self.flags:#04x} aux={self.aux:#x} ts={self.ts})"


class Frame:
    def __init__(self, sof):
        self.sof = sof
        self.bytes, self.byte_flags, self.byte_ts = [], [], []
        self.eof = None

    @property
    def data(self):
        return bytes(self.bytes)

    @property
    def own(self):
        return bool(self.byte_flags) and all(f & 0x10 for f in self.byte_flags)

    @property
    def crc_ok(self):
        return bool(self.eof.flags & 1)

    def __repr__(self):
        return f"Frame({self.data.hex()} sof={self.sof.ts} eof={self.eof.ts if self.eof else None})"


def decode_stream(words):
    """words -> list of items: Frame, or the Ev of a TX_DONE / OVERFLOW / TS_ROLLOVER. Raises AssertionError on a malformed stream
    (type 0 or reserved types, reserved bits set, BYTE outside a frame, a frame that does not close properly)."""
    items, cur = [], None
    for w in words:
        e = Ev(w)
        assert e.type in TYPE_NAMES and e.type != 0, f"invalid or reserved event type in {w:#018x}"
        if e.type == 1:
            assert cur is None, f"SOF inside an open frame: {e} (open {cur})"
            assert e.flags == 0 and e.aux == 0, f"reserved bits in {e}"
            cur = Frame(e)
        elif e.type == 2:
            if cur is None:                              # a lost SOF (overflow) is reported by an OVERFLOW event; callers decide
                raise AssertionError(f"BYTE outside a frame: {e}")
            assert e.flags & 0xE0 == 0 and e.aux < 256, f"reserved bits in {e}"
            cur.bytes.append(e.aux)
            cur.byte_flags.append(e.flags)
            cur.byte_ts.append(e.ts)
        elif e.type == 3:
            assert cur is not None, f"EOF without SOF: {e}"
            assert e.flags & 0x80 == 0, f"reserved bit in {e}"
            cur.eof = e
            if not (e.flags & 0x40):                     # overflow_in_frame: BYTEs may be missing
                assert e.aux == len(cur.bytes) or e.aux == 4095, f"EOF count {e.aux} but {len(cur.bytes)} BYTE events: {cur}"
            items.append(cur)
            cur = None
        else:
            if e.type == 4:
                assert e.flags & 0xFE == 0 and e.aux > 0, f"OVERFLOW {e}"
            elif e.type == 5:
                assert e.flags == 0 and e.ts == 0, f"TS_ROLLOVER {e}"
            elif e.type == 6:
                assert e.flags & 0xF0 == 0, f"TX_DONE reserved bits {e}"
            items.append(e)
    return items, cur


def frames_of(items):
    return [x for x in items if isinstance(x, Frame)]


def events_of(items, typ):
    return [x for x in items if isinstance(x, Ev) and x.type == typ]
