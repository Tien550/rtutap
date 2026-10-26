"""Host tests (gcc, ASan/UBSan) of the firmware logic modules rtutap_adapter.c (ADAPTER transparent converter) and rtutap_selftest.c (LOOPBACK self-test judge).
Run from WSL: python3 platform/ag32/rtutap_sniff/test/test_adapter_selftest.py   (the pytest wrapper tb/platform/test_platform.py::test_firmware_logic does the same)."""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', 'src')
sys.path.insert(0, HERE)
from test_fmt import ev, frame, crc16  # noqa: E402

CHAR_US = 1146            # 11 bits at 9600 baud


def build(cli, *srcs):
    exe = os.path.join(tempfile.gettempdir(), cli.replace('.c', ''))
    subprocess.check_call(['gcc', '-Wall', '-Wextra', '-Werror', '-O1', '-fsanitize=address,undefined', '-o', exe, os.path.join(HERE, cli)] + [os.path.join(SRC, s) for s in srcs])
    return exe


def run(exe, text):
    return subprocess.run([exe], input=text, capture_output=True, text=True, check=True).stdout.splitlines()


# ------------------------------------------------------------------------------------------------------------------------------------------ adapter
def adapter():
    exe = build('ad_cli.c', 'rtutap_adapter.c')
    A = lambda cmds: run(exe, '\n'.join(cmds) + '\n')
    stats = lambda out: dict(kv.split('=') for kv in out[-1].split()[1:])

    # t3.5 of the bus config
    out = A(['t35 9600 11', 't35 19200 11', 't35 38400 11', 't35 115200 11', 't35 9600 10', 't35 1200 11'])
    assert out[:6] == ['T35 4010', 'T35 2005', 'T35 1750', 'T35 1750', 'T35 3646', 'T35 32083'], out
    # DE lead rule: ceil(150 ns / tick16), at least 1 tick
    out = A(['lead 1200', 'lead 9600', 'lead 19200', 'lead 115200', 'lead 460800', 'lead 921600', 'lead 1000000', 'lead 2500000', 'lead 10000000'])
    assert [l for l in out if l.startswith('LEAD')] == ['LEAD 1200 1', 'LEAD 9600 1', 'LEAD 19200 1', 'LEAD 115200 1', 'LEAD 460800 2', 'LEAD 921600 3', 'LEAD 1000000 3', 'LEAD 2500000 6', 'LEAD 10000000 24'], out
    # the PC writes a frame: bytes 1146 us apart; the frame goes to the transmitter t3.5 after the last byte, never earlier; no CRC added
    req = [1, 3, 0, 0, 0, 1, 0x84, 0x0A]
    cmds = ['cfg 4010 0']
    t = 1000
    for i, b in enumerate(req):
        cmds += [f'b {b:02x} {t}', f'p {t + 100}']
        t += CHAR_US
    last = t - CHAR_US
    cmds += [f'p {last + 4009}']
    out = A(cmds)
    assert not [l for l in out if l.startswith('TX')], out                       # 4009 us after the last byte: still waiting
    out = A(cmds + [f'p {last + 4010}'])
    assert [l for l in out if l.startswith('TX')] == ['TX 8 01 03 00 00 00 01 84 0a'], out
    # two frames separated by the silence -> two transmissions; the second waits for the transmitter
    cmds = ['cfg 4010 0', 'b 01 0', 'b 02 1146', 'p 6000', 'b 03 8000', 'b 04 9146', 'p 10000', 'p 14000']
    out = A(cmds)
    assert [l for l in out if l.startswith('TX')] == ['TX 2 01 02'], out         # the transmitter is busy after the first frame (harness: idle 0 until told)
    out = A(cmds + ['idle 1', 'p 14100'])
    assert [l for l in out if l.startswith('TX')] == ['TX 2 01 02', 'TX 2 03 04'], out
    assert stats(out)['frames_tx'] == '2' and stats(out)['dropped_frames'] == '0'
    # three frames while busy: the first is kept, the next ones are dropped and counted
    cmds = ['cfg 4010 0', 'b 01 0', 'p 5000', 'b 02 10000', 'p 15000', 'b 03 20000', 'p 25000', 'b 04 30000', 'p 35000']
    out = A(cmds)
    s = stats(out)
    assert [l for l in out if l.startswith('TX')] == ['TX 1 01'] and s['dropped_frames'] == '2' and s['pend'] == '1', out
    out = A(cmds + ['idle 1', 'p 36000'])
    assert [l for l in out if l.startswith('TX')] == ['TX 1 01', 'TX 1 02'], out
    # a frame longer than the TX FIFO: 256 bytes kept, the rest dropped and counted
    cmds = ['cfg 4010 0'] + [f'b {i & 255:02x} {i * 1146}' for i in range(300)] + [f'p {300 * 1146 + 5000}']
    out = A(cmds)
    tx = [l for l in out if l.startswith('TX')]
    assert len(tx) == 1 and tx[0].startswith('TX 256 00 01 02') and stats(out)['dropped_bytes'] == '44', (tx[:1], stats(out))
    # time wraps at 2^32 us
    base = (1 << 32) - 3000
    out = A(['cfg 4010 0', f'b 55 {base}', f'p {base + 2000}', f'p {(base + 4010) & 0xFFFFFFFF}'])
    assert [l for l in out if l.startswith('TX')] == ['TX 1 55'], out
    # counters: frames_in = frames_tx + frames_dropped + the frame still queued; bytes_in counts every byte; TX_DONE events are counted, flags make them bad
    out = A(['cfg 4010 0', 'b 01 0', 'p 5000', 'b 02 10000', 'p 15000', 'b 03 20000', 'p 25000', 'e %016x' % ev(6, 0, 1, 1), 'e %016x' % ev(6, 0x05, 1, 2)])
    s = stats(out)
    assert (s['frames_in'], s['bytes_in'], s['frames_tx'], s['dropped_frames'], s['pend'], s['tx_done'], s['tx_done_bad']) == ('3', '3', '1', '1', '1', '2', '1'), s
    # reset drops what is in flight
    out = A(['cfg 4010 0', 'b 01 0', 'b 02 1146', 'reset', 'p 9000'])
    assert not [l for l in out if l.startswith('TX')] and stats(out)['cur'] == '0', out
    # bus -> PC: BYTE events without own_tx are forwarded raw (also with errors), everything else is consumed silently, own echo skipped
    evs = [ev(1, 0, 0, 100), ev(2, 0, 0x01, 100), ev(2, 0x01, 0x03, 1200), ev(2, 0x02, 0xFF, 2300), ev(2, 0x10, 0x55, 3400), ev(3, 1, 4, 5000), ev(6, 0, 4, 5001), ev(4, 0, 7, 5002), ev(5, 0, 1, 0)]
    out = A(['cfg 4010 0'] + [f'e {w:016x}' for w in evs])
    assert [l for l in out if l.startswith('PC')] == ['PC 01', 'PC 03', 'PC ff'], out
    s = stats(out)
    assert s['to_pc'] == '3' and s['own_skipped'] == '1' and s['events'] == '9'
    out = A(['cfg 4010 1'] + [f'e {w:016x}' for w in evs])                         # debug build: the echo is forwarded as well
    assert [l for l in out if l.startswith('PC')] == ['PC 01', 'PC 03', 'PC ff', 'PC 55'], out
    # USB link (Phase 7c): complete frames are offered by the USB framer; one waits in the hand-over slot, a second offer is refused (the caller keeps it queued: nothing is lost),
    # the transmitter takes the frame at the next poll once it is idle; length 0 and > 256 are refused
    out = A(['cfg 4010 0', 'o 01 02 03', 'o 04 05', 'p 100', 'idle 1', 'p 200', 'o 04 05', 'p 300', 'o', 'o ' + ' '.join(['aa'] * 257), 'o ' + ' '.join(['bb'] * 256), 'idle 1', 'p 400'])
    assert [l for l in out if l.startswith('OFFER')] == ['OFFER 1', 'OFFER 0', 'OFFER 1', 'OFFER 0', 'OFFER 0', 'OFFER 1'], out
    assert [l for l in out if l.startswith('TX')] == ['TX 3 01 02 03', 'TX 2 04 05', 'TX 256 ' + ' '.join(['bb'] * 256)], out
    s = stats(out)
    assert (s['frames_in'], s['bytes_in'], s['frames_tx'], s['dropped_frames'], s['pend']) == ('3', '261', '3', '0', '0'), s
    print('rtutap_adapter: all tests passed')


def realtime_frame(n_bytes=8, lead_tail_us=209, loop_us=23, byte_gap=CHAR_US, seed=1):
    """Replays main.c at real UART0 timing: `n_bytes` bytes of ONE PC frame 1146 us apart (the DAP-Link keeps a PC write contiguous, docs/phase7b_dlcheck.md), the main loop
    iterating every ~loop_us, taking `now` at the top of the iteration and stamping the bytes it reads a few us later (exactly the order in main.c), the transmitter busy for
    lead + n * 1146 + tail after every hand-over. Returns the hand-overs [(t, bytes)] and the statistics line."""
    import random
    rnd = random.Random(seed)
    exe = build('ad_cli.c', 'rtutap_adapter.c')
    frame = bytes([1, 3, 0, 0, 0, 1, 0x84, 0x0A][:n_bytes]) if n_bytes <= 8 else bytes(range(n_bytes))
    arrivals = [(10_000 + i * byte_gap, frame[i]) for i in range(len(frame))]
    cmds = ['cfg 4010 0', f'txmodel {CHAR_US} {lead_tail_us}']
    t, k = 0, 0
    while t < arrivals[-1][0] + 30_000:
        now = t                                          # main(): uint32_t now = UTIL_GetUSec(); ... at the top of the iteration
        stamp = t + 6 + rnd.randrange(8)                 # ... then drain() and service_uart_rx(): the bytes are stamped later than `now`
        while k < len(arrivals) and arrivals[k][0] <= stamp:
            cmds.append(f'b {arrivals[k][1]:02x} {stamp}')
            k += 1
        cmds.append(f'pn {now}')
        t += loop_us + rnd.randrange(8)
    out = run(exe, chr(10).join(cmds) + chr(10))
    tx = [(int(out[i].split()[1]), bytes(int(x, 16) for x in out[i + 1].split()[2:])) for i in range(len(out)) if out[i].startswith('AT ')]
    return frame, tx, out[-1]


def adapter_realtime():
    """regression of the bench bug of 2026-10-26: a multi-byte PC frame must reach the transmitter as ONE frame (docs/phase7b_plan.md)"""
    for n in (2, 8, 25, 100, 256):
        for seed in range(6):
            frame, tx, stats = realtime_frame(n, seed=seed)
            assert len(tx) == 1 and tx[0][1] == frame, f'{n} bytes, seed {seed}: {len(tx)} hand-overs {[(t, b.hex()) for t, b in tx]}  {stats}'
            assert 'dropped_frames=0' in stats and 'dropped_bytes=0' in stats, stats
            t_last_byte = 10_000 + (n - 1) * CHAR_US
            assert tx[0][0] - t_last_byte >= 4010 - 40, f'frame handed over {tx[0][0] - t_last_byte} us after the last byte, t3.5 is 4010 us'
    # two frames separated by more than t3.5 stay two frames, a pend + a new frame while the transmitter is busy are not lost either (the queue holds one)
    print('rtutap_adapter real-time: all tests passed')


# ------------------------------------------------------------------------------------------------------------------------------------------ self-test
def selftest_stream(cycles=10, rsp_us=20_320, bad_every=5, tamper=None):
    """what the core reports for the firmware's schedule: own frames, TX_DONE (end of the last stop bit), response rsp_us after the request EOF"""
    req_full = bytes([1, 3, 0, 0, 0, 1]) + crc16(bytes([1, 3, 0, 0, 0, 1])).to_bytes(2, 'little')
    resp5 = bytes([1, 3, 2, 0x12, 0x34])
    resp_full = resp5 + crc16(resp5).to_bytes(2, 'little')
    bad = resp5 + bytes([0xDE, 0xAD])
    assert req_full.hex() == '010300000001840a' and resp_full.hex() == '0103021234b533'
    words, t = [], 30_000
    for i in range(cycles):
        for kind in ('req', 'resp', 'bad'):
            if kind == 'bad' and i % bad_every != bad_every - 1:
                continue
            data, ok = {'req': (req_full, True), 'resp': (resp_full, True), 'bad': (bad, False)}[kind]
            if kind == 'resp':
                t = t_eof + rsp_us
            elif kind == 'bad':
                t = t_eof + 20_320
            fl = dict(own=True, crc_ok=ok)
            if tamper:
                data, fl = tamper(i, kind, data, fl)
            if data is not None:
                words += frame(data, t, **fl)
                words.append(ev(6, 0, 8 if kind == 'req' else 7, t + len(data) * CHAR_US))
            t_eof = t + len(data if data else req_full) * CHAR_US
        t = t_eof + 150_000
    return words


def selftest():
    exe = build('st_cli.c', 'rtutap_fmt.c', 'rtutap_selftest.c')

    def verdict(words, cycles=10, extra=0):
        out = run(exe, f'cycles {cycles} extra_errors {extra}\n' + ''.join(f'{w:016x}\n' for w in words))
        # the LED verdict is derived from the judge's own result for EVERY case (PASS result -> VD 1, anything else -> VD 2): a failing test can never show the PASS pattern
        assert out[-2] == ('VD 1' if out[-1].startswith('SELFTEST PASS') else 'VD 2'), out[-2:]
        return out[-1]

    v = verdict(selftest_stream())
    assert v.startswith('SELFTEST PASS cycles=10 req=10 resp=10 bad=2 other=0 tx_done=22 rsp_ms=20.320..20.320'), v
    # a lone cycle count that does not divide by 5
    v = verdict(selftest_stream(7), 7)
    assert v.startswith('SELFTEST PASS cycles=7 req=7 resp=7 bad=1'), v
    # failures
    def drop(kind, which):
        return lambda i, k, d, fl: (None, fl) if (k == kind and i == which) else (d, fl)
    cases = [
        ('missing response', selftest_stream(tamper=drop('resp', 3)), 'responses'),
        ('missing request', selftest_stream(tamper=drop('req', 3)), 'requests'),
        ('missing bad frame', selftest_stream(tamper=drop('bad', 4)), 'bad-CRC frames'),
        ('response too slow', selftest_stream(rsp_us=21_600), 'response time'),
        ('response too fast', selftest_stream(rsp_us=19_400), 'response time'),
        ('wrong CRC flag on a request', selftest_stream(tamper=lambda i, k, d, fl: (d, dict(fl, crc_ok=False)) if (k == 'req' and i == 2) else (d, fl)), 'CRC/own_tx/error flags'),
        ('request not marked own_tx', selftest_stream(tamper=lambda i, k, d, fl: (d, dict(fl, own=False)) if (k == 'req' and i == 2) else (d, fl)), 'CRC/own_tx/error flags'),
        ('corrupted data byte', selftest_stream(tamper=lambda i, k, d, fl: (bytes([d[0] ^ 1]) + d[1:], fl) if (k == 'resp' and i == 1) else (d, fl)), 'unexpected frames'),
        ('bad frame with a good CRC flag', selftest_stream(tamper=lambda i, k, d, fl: (d, dict(fl, crc_ok=True)) if k == 'bad' else (d, fl)), 'CRC/own_tx/error flags'),
    ]
    for name, words, reason in cases:
        v = verdict(words)
        assert v.startswith('SELFTEST FAIL') and reason in v, f'{name}: {v}'
    # stray frame from the bus, TX_DONE flags, overflow, caller errors
    w = selftest_stream() + frame(bytes([9, 3, 2, 0, 0]) + crc16(bytes([9, 3, 2, 0, 0])).to_bytes(2, 'little'), 9_000_000)
    assert 'unexpected frames' in verdict(w), verdict(w)
    w = selftest_stream()
    k = max(i for i, x in enumerate(w) if x >> 60 == 6)
    w[k] = ev(6, 0x01, 7, w[k] & ((1 << 40) - 1))                     # collision flag on the last TX_DONE
    assert 'TX_DONE' in verdict(w), verdict(w)
    w = selftest_stream()
    k = max(i for i, x in enumerate(w) if x >> 60 == 6)
    w[k] = ev(6, 0x00, 5, w[k] & ((1 << 40) - 1))                     # wrong character count
    assert 'TX_DONE' in verdict(w), verdict(w)
    assert 'stream/overflow errors' in verdict(selftest_stream() + [ev(4, 0, 3, 9_100_000)])
    assert 'stream/overflow errors' in verdict(selftest_stream(), extra=1)
    assert 'SELFTEST FAIL' in verdict([])                              # nothing at all
    # verdict -> LED pattern: PASS = 3 blinks, FAIL = 1 blink (all four LEDs, 400 ms on / 400 ms off), then the mode display (pattern over); no verdict = nothing
    exe = build('vd_cli.c', 'rtutap_selftest.c')

    def pat(v, us):
        return run(exe, f'{v} {us}' + chr(10))[0]
    on, off, over = '1 F', '1 0', '0 AA'
    for us, want in [(0, on), (1, on), (399_999, on), (400_000, off), (799_999, off), (800_000, on), (1_199_999, on), (1_200_000, off), (1_600_000, on), (2_000_000, off),
                     (2_399_999, off), (2_400_000, over), (4_294_967_295, over)]:
        assert pat(1, us) == want, ('PASS', us, pat(1, us))
    for us, want in [(0, on), (399_999, on), (400_000, off), (799_999, off), (800_000, over), (1_600_000, over), (4_294_967_295, over)]:
        assert pat(2, us) == want, ('FAIL', us, pat(2, us))
    assert pat(0, 0) == over and pat(0, 500_000) == over and pat(7, 0) == over            # no / unknown verdict: the mode display is left alone
    assert pat(1, 1_000_000) != pat(2, 1_000_000)                                         # PASS and FAIL are told apart (at 1 s PASS still blinks, FAIL is over)
    assert pat(1, 1_800_000) != pat(2, 1_800_000)
    print('rtutap_selftest: all tests passed')


if __name__ == '__main__':
    adapter()
    adapter_realtime()
    selftest()
