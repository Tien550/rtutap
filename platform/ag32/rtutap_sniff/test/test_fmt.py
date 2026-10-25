"""Golden tests of platform/ag32/rtutap_sniff/src/rtutap_fmt.c (host build). The encoder here follows docs/event_format.md independently of the C code.
   Run from WSL: python3 platform/ag32/rtutap_sniff/test/test_fmt.py      (also: make -C ... is not needed, gcc is called directly)"""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', 'src')
M40 = (1 << 40) - 1


def ev(typ, flags=0, aux=0, ts=0):
    return (typ << 60) | (flags << 52) | (aux << 40) | (ts & M40)


def crc16(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def frame(data, t0, own=False, crc_ok=True, eof_flags=None, eof_count=None, bytes_flags=0):
    """SOF, BYTEs 1146 us apart (9600 8E1), EOF at the end of the last stop bit"""
    out = [ev(1, 0, 0, t0)]
    for i, b in enumerate(data):
        out.append(ev(2, (0x10 if own else 0) | bytes_flags, b, t0 + i * 1146))
    fl = (1 if crc_ok else 0) if eof_flags is None else eof_flags
    out.append(ev(3, fl, len(data) if eof_count is None else eof_count, t0 + len(data) * 1146))
    return out


def run(words):
    exe = os.path.join(tempfile.gettempdir(), 'fmt_cli')
    subprocess.check_call(['gcc', '-Wall', '-Wextra', '-Werror', '-O1', '-fsanitize=address,undefined', '-o', exe, os.path.join(HERE, 'fmt_cli.c'),
                           os.path.join(SRC, 'rtutap_fmt.c')])
    txt = ''.join(('#\n' if w == '#' else f'{w:016x}\n') for w in words)
    return subprocess.run([exe], input=txt, capture_output=True, text=True, check=True).stdout.splitlines()


def hx(b):
    return ' '.join(f'{x:02X}' for x in b)


def main():
    req = bytes([1, 3, 0, 0, 0, 1]); req += crc16(req).to_bytes(2, 'little')
    assert req.hex() == '010300000001840a'
    resp = bytes([1, 3, 2, 0x12, 0x34]); resp += crc16(resp).to_bytes(2, 'little')
    bad = bytes([1, 3, 2, 0x12, 0x34, 0xDE, 0xAD])
    t = 12_345_678
    w = frame(req, t, own=True) + [ev(6, 0, 8, t + 8 * 1146)]
    w += frame(resp, t + 8 * 1146 + 20_000, own=True)
    w += frame(bad, t + 1_000_000, own=True, crc_ok=False)
    out = run(w)
    exp0 = f'[12.345678] len=8 CRC=OK TX gap=- ' + ' ' + hx(req)
    assert out[0] == exp0, (out[0], exp0)
    assert out[1] == '[12.354846] TX_DONE bytes=8 flags=none', out[1]
    exp2 = f'[12.374846] len=7 CRC=OK TX gap=+{(20000 + 0) / 1000:.3f}ms  ' + hx(resp)
    assert out[2] == exp2, (out[2], exp2)
    assert out[3].startswith('[13.345678] len=7 CRC=BAD TX gap=+'), out[3]
    assert out[3].endswith('  ' + hx(bad)), out[3]
    assert out[4] == 'STATS events=%d frames=3 bad=1 tx_frames=3 tx_done=1 ovf=0 lost=0 errors=0 orphan=0' % len(w), out[4]

    # error flags, foreign (non-own) frame, mixed own, overflow-in-frame count mismatch, TX_DONE flags
    out = run(frame(b'\x01\x03\x02\x00\x05', 1000, crc_ok=False, eof_flags=0b0001010, bytes_flags=1))
    assert out[0] == '[0.001000] len=5 CRC=BAD ERR=par,gap gap=-  01 03 02 00 05', out[0]
    out = run(frame(b'\x01\x02', 5, eof_flags=0b0010001))
    assert out[0] == '[0.000005] len=2 CRC=OK ERR=short gap=-  01 02', out[0]
    out = run([ev(1, 0, 0, 10), ev(2, 0, 0x55, 10), ev(3, 0b1000000, 9, 50)])
    assert out[0] == '[0.000010] len=9 got=1 CRC=BAD ERR=ovf gap=-  55', out[0]
    out = run([ev(6, 0b0101, 3, 7), ev(6, 0b1000, 0, 8), ev(4, 1, 4095, 99), ev(4, 0, 17, 100)])
    assert out[0] == '[0.000007] TX_DONE bytes=3 flags=collision,aborted', out[0]
    assert out[1] == '[0.000008] TX_DONE bytes=0 flags=backed_off', out[1]
    assert out[2] == '[0.000099] OVERFLOW lost=4095 sat=1', out[2]
    assert out[3] == '[0.000100] OVERFLOW lost=17 sat=0', out[3]
    assert out[4].endswith('ovf=2 lost=4112 errors=0 orphan=0'), out[4]

    # stream errors: BYTE outside a frame, EOF without SOF, SOF inside an open frame, invalid type 0, reserved type 9 skipped
    out = run([ev(2, 0, 1, 1), ev(3, 1, 1, 2), ev(1, 0, 0, 3), ev(1, 0, 0, 4), ev(0), ev(9, 0, 0, 5)])
    assert out[-1] == 'STATS events=6 frames=0 bad=0 tx_frames=0 tx_done=0 ovf=0 lost=0 errors=3 orphan=1', out[-1]

    # timestamp rollover: epoch 1 after TS_ROLLOVER; a late event stamped in the upper half belongs to the previous epoch
    late = ev(6, 0, 1, (1 << 40) - 50)
    out = run([ev(5, 0, 1, 0), late, ev(6, 0, 1, 20)])
    assert out[0] == '[1099511.627726] TX_DONE bytes=1 flags=none', out[0]       # (2^40 - 50) us, epoch 0
    assert out[1] == '[1099511.627796] TX_DONE bytes=1 flags=none', out[1]       # 2^40 + 20 us
    # long frame: only the first 256 bytes are kept
    data = bytes(range(256)) + b'\x77\x88'
    out = run(frame(data, 0, crc_ok=True, eof_flags=0b100001, eof_count=258))
    assert out[0].startswith('[0.000000] len=258 CRC=OK ERR=long gap=-  00 01 02') and out[0].endswith('FE FF ...'), out[0][-30:]
    # restart (run 0 -> 1): epoch, gap reference and open frame forgotten, counters kept
    out = run(frame(req, 100) + ['#'] + frame(req, 50))
    assert 'gap=-' in out[1] and out[2].endswith('frames=2 bad=0 tx_frames=0 tx_done=0 ovf=0 lost=0 errors=0 orphan=0'), out
    print('rtutap_fmt: all golden tests passed')


if __name__ == '__main__':
    main()
