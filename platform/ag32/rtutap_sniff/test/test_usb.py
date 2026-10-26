"""Host tests (gcc, ASan/UBSan) of the firmware's USB-link logic, platform/ag32/rtutap_sniff/src/rtutap_usb.c (docs/phase7c_usb_plan.md): ADAPTER frame boundaries from a USB
byte stream, USB line coding -> bus config, the `@CFG` command and the key parser of the text modes, the USB serial number, the flash-UID guard, the baud divisor.
Run from WSL: python3 platform/ag32/rtutap_sniff/test/test_usb.py [--mutants]   (the pytest wrapper tb/platform/test_platform.py does the same; the mutant run is `make mutate-platform`).

Mutation check (CLAUDE.md): MUTANTS damages rtutap_usb.c on purpose; every mutant must make usb_logic() fail."""
import os, random, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', 'src')
IDLE = 3000


def build(srcdir=SRC, name='usb_cli'):
    exe = os.path.join(tempfile.mkdtemp(prefix='rtusb_'), name)
    # the harness includes ../src/rtutap_usb.h: for a mutated copy the copy lives in <tmp>/src and the harness in <tmp>/test
    root = os.path.dirname(os.path.dirname(os.path.abspath(os.path.join(srcdir, 'rtutap_usb.c'))))
    cli = os.path.join(HERE, 'usb_cli.c')
    if os.path.abspath(srcdir) != os.path.abspath(SRC):
        os.makedirs(os.path.join(root, 'test'), exist_ok=True)
        shutil.copy(cli, os.path.join(root, 'test', 'usb_cli.c'))
        cli = os.path.join(root, 'test', 'usb_cli.c')
    subprocess.check_call(['gcc', '-Wall', '-Wextra', '-Werror', '-O1', '-fsanitize=address,undefined', '-o', exe, cli, os.path.join(srcdir, 'rtutap_usb.c')])
    return exe


def run(exe, cmds):
    r = subprocess.run([exe], input='\n'.join(cmds) + '\n', capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f'harness failed ({r.returncode}): {r.stderr[:400]}')
    return r.stdout.splitlines()


def hx(b):
    return ' '.join(f'{x:02x}' for x in b)


def frames_of(out):
    return [bytes(int(x, 16) for x in l.split()[2:]) for l in out if l.startswith('FRAME')]


def stats(out):
    l = [l for l in out if l.startswith('UF')][-1]
    return {k: int(v) for k, v in (kv.split('=') for kv in l.split()[1:])}


# ------------------------------------------------------------------------------------------------------------------------------------------ framer
def framer(exe):
    req = bytes([1, 3, 0, 0, 0, 1, 0x84, 0x0A])
    # one write of 8 bytes: the frame ends exactly IDLE after the last byte, not before
    out = run(exe, ['uf 3000', f'put 1000 {hx(req)}', 'poll 3999', 'pop', 'poll 4000', 'pop', 'pop'])
    assert out[0] == 'TAKEN 8' and out[1] == 'NOFRAME' and frames_of(out) == [req] and out[-1] == 'NOFRAME', out
    # the clock read before the bytes were stamped (older time): zero elapsed, not 2^32 - x
    out = run(exe, ['uf 3000', f'put 5000 {hx(req)}', 'poll 4990', 'pop', 'poll 7999', 'pop', 'poll 8000', 'pop'])
    assert frames_of(out) == [req] and out[1] == 'NOFRAME' and out[2] == 'NOFRAME', out
    # byte-by-byte writer (plan D1 condition): 100 separate one-byte packets 0.5 ms apart = ONE frame, 3 ms after the last byte
    data = bytes(range(100))
    cmds = ['uf 3000']
    for i, b in enumerate(data):
        cmds += [f'put {10000 + i * 500} {b:02x}', f'poll {10000 + i * 500 + 499}', 'pop']
    last = 10000 + 99 * 500
    cmds += [f'poll {last + 2999}', 'pop', f'poll {last + 3000}', 'pop']
    out = run(exe, cmds)
    assert frames_of(out) == [data], out[-3:]
    assert not [l for l in out[:-1] if l.startswith('FRAME')], 'a frame was cut inside the write'
    assert stats(run(exe, cmds + ['ufstats']))['frames'] == 1
    # inter-packet gap just below the idle time keeps the frame together, at the idle time it is two frames
    out = run(exe, ['uf 3000', 'put 0 01', 'put 2999 02', 'poll 5998', 'pop', 'poll 5999', 'pop'])
    assert frames_of(out) == [b'\x01\x02'], out
    out = run(exe, ['uf 3000', 'put 0 01', 'poll 3000', 'put 3000 02', 'poll 6000', 'pop', 'pop'])
    assert frames_of(out) == [b'\x01', b'\x02'], out
    # packetised writes (64-byte packets 100 us apart): multiples of 64 have no ZLP and end by the timeout, 256 ends at once
    for n in (1, 63, 64, 65, 127, 128, 129, 192, 200, 255):
        d = bytes((7 * i + 3) & 255 for i in range(n))
        cmds = ['uf 3000']
        for k, p in enumerate(range(0, n, 64)):
            cmds.append(f'put {1000 + k * 100} {hx(d[p:p + 64])}')
        end = 1000 + ((n - 1) // 64) * 100
        cmds += [f'poll {end + 2999}', 'pop', f'poll {end + 3000}', 'pop']
        out = run(exe, cmds)
        assert frames_of(out) == [d], (n, out[-3:])
    d = bytes(range(256))
    out = run(exe, ['uf 3000'] + [f'put {1000 + k * 100} {hx(d[k * 64:k * 64 + 64])}' for k in range(4)] + ['pop', 'ufstats'])
    assert frames_of(out) == [d] and stats(out)['full'] == 1 and stats(out)['idle'] == 0, out        # no poll at all: the 256th byte closes the frame
    # a 300-byte write: 256 + 44 (the limit of one ADU), counted as one frame closed by length and one by the timeout
    out = run(exe, ['uf 3000', 'gen 1000 300 0', 'poll 4000', 'pop', 'pop', 'ufstats'])
    f = frames_of(out)
    assert out[0] == 'TAKEN 300' and [len(x) for x in f] == [256, 44] and f[0] + f[1] == bytes(i & 255 for i in range(300)), out
    assert stats(out)['full'] == 1 and stats(out)['idle'] == 1
    # time wraps at 2^32 us
    base = (1 << 32) - 1000
    out = run(exe, ['uf 3000', f'put {base} 55', f'poll {(base + 2999) & 0xFFFFFFFF}', 'pop', f'poll {(base + 3000) & 0xFFFFFFFF}', 'pop'])
    assert frames_of(out) == [b'\x55'] and out[1] == 'NOFRAME', out
    # lossless back-pressure: 8 frames fill the queue, the next bytes are refused (they stay in the USB FIFO, the endpoint NAKs), one pop makes room, nothing is lost or reordered
    fr = [bytes([i] * (i + 1)) for i in range(12)]
    cmds = ['uf 3000']
    t = 0
    for i in range(8):
        cmds += [f'put {t} {hx(fr[i])}', f'poll {t + 3000}']
        t += 10000
    cmds += ['room', f'put {t} {hx(fr[8])}', 'backlog 9', 'backlog 9', 'backlog 9', 'ufstats', 'pop', 'room', f'put {t + 100} {hx(fr[8])}', 'backlog 0', f'poll {t + 3100}']
    cmds += ['pop'] * 9
    out = run(exe, cmds)
    assert out[8] == 'ROOM 0' and out[9] == 'TAKEN 0', out[:12]
    assert stats(out)['stalls'] == 1, stats(out)                                              # one episode, not one per pass
    assert frames_of(out) == fr[:9], [len(x) for x in frames_of(out)]
    # the same queue state, but a partially filled last slot still accepts the rest of its frame
    out = run(exe, ['uf 3000'] + sum(([f'gen {i * 10000} 5 {i}', f'poll {i * 10000 + 3000}'] for i in range(7)), []) + ['gen 100000 10 0', 'room', 'gen 100010 10 10', 'poll 200000', 'pop', 'pop', 'pop', 'pop', 'pop', 'pop', 'pop', 'pop'])
    assert 'ROOM 246' in out and frames_of(out)[7] == bytes(range(20)), out
    # a long write into a nearly full queue is taken up to the end of the last slot (256), the rest is refused
    out = run(exe, ['uf 3000'] + sum(([f'gen {i * 10000} 5 {i}', f'poll {i * 10000 + 3000}'] for i in range(7)), []) + ['gen 100000 300 0', 'room', 'ufstats'])
    assert 'TAKEN 256' in out and 'ROOM 0' in out, out
    # two requests written less than the idle time apart are ONE frame (documented limit of the rule), and the pipelining master is outside the contract
    out = run(exe, ['uf 3000', f'put 0 {hx(req)}', f'put 2000 {hx(req)}', 'poll 5000', 'pop', 'pop'])
    assert frames_of(out) == [req + req], out
    # reset drops what is queued and counts it
    out = run(exe, ['uf 3000', 'put 0 01 02', 'poll 3000', 'put 4000 03', 'ufreset', 'ufstats', 'pop', 'room'])
    s = stats(out)
    assert s['discarded_frames'] == 2 and s['discarded_bytes'] == 3 and s['ready'] == 0 and s['cur'] == 0 and 'NOFRAME' in out and out[-1] == 'ROOM 256', out
    # random packetisation / timing against a model: frames come out whole, in order, none lost, none merged
    for seed in range(40):
        rnd = random.Random(seed)
        nfr = rnd.randrange(1, 8)
        fr = [bytes(rnd.randrange(256) for _ in range(rnd.choice([1, 2, 8, 25, 64, 100, 128, 255, rnd.randrange(1, 256)]))) for _ in range(nfr)]
        cmds = ['uf 3000']
        t = rnd.randrange(1 << 32)
        for f in fr:
            p = 0
            while p < len(f):
                k = min(len(f) - p, rnd.choice([1, 2, 7, 64, 64, rnd.randrange(1, 65)]))
                cmds.append(f'put {t & 0xFFFFFFFF} {hx(f[p:p + k])}')
                last = t
                p += k
                t += rnd.randrange(70, 2900)
                for _ in range(rnd.randrange(0, 3)):
                    cmds.append(f'poll {(last + rnd.randrange(0, (t - last))) & 0xFFFFFFFF}')
            t = last + 3000 + rnd.randrange(0, 5000)
            cmds.append(f'poll {t & 0xFFFFFFFF}')
            if rnd.random() < 0.5: cmds.append('pop')
            t += rnd.randrange(0, 4000)
        cmds += [f'poll {(t + 10000) & 0xFFFFFFFF}'] + ['pop'] * (nfr + 2)
        got = frames_of(run(exe, cmds))
        assert got == fr, (seed, len(got), len(fr))


# ------------------------------------------------------------------------------------------------------------------------------------------ line coding, @CFG
def line_coding(exe):
    cmds, exp = [], []
    for rate in (0, 1, 1199, 1200, 1201, 9600, 19200, 115199, 115200, 115201, 230400, 0xFFFFFFFF):
        for stop in range(4):
            for par in range(6):
                for bits in (5, 6, 7, 8, 16):
                    cmds.append(f'lc {rate} {stop} {par} {bits}')
                    ok = bits == 8 and 1200 <= rate <= 115200 and stop in (0, 2) and par in (0, 1, 2)
                    exp.append(f'LC 1 {rate} {(0, 2, 1)[par]} {(1, 0, 2)[stop]}' if ok else 'LC 0')
    assert run(exe, cmds) == exp
    # the common settings, explicitly
    out = run(exe, ['lc 9600 0 2 8', 'lc 19200 2 0 8', 'lc 115200 0 1 8', 'lc 300 0 0 8', 'lc 9600 0 2 7', 'lc 9600 1 0 8', 'lc 9600 0 3 8'])
    assert out == ['LC 1 9600 1 1', 'LC 1 19200 0 2', 'LC 1 115200 2 1', 'LC 0', 'LC 0', 'LC 0', 'LC 0'], out
    out = run(exe, [f'bus 9600 {p} {s}' for p in (0, 1, 2) for s in (1, 2)])
    assert out == ['BUS 0 10', 'BUS 4 11', 'BUS 1 11', 'BUS 5 12', 'BUS 2 11', 'BUS 6 12'], out
    cfgs = [(9600, 1, 1), (9600, 1, 2), (9600, 0, 1), (9600, 2, 1), (19200, 1, 1)]
    out = run(exe, [f"eq {a[0]} {a[1]} {a[2]} {b[0]} {b[1]} {b[2]}" for a in cfgs for b in cfgs])
    assert out == [f"EQ {int(a == b)}" for a in cfgs for b in cfgs], out


def cfg(exe):
    good = [('@CFG 9600 E 1', (9600, 1, 1)), ('@CFG 19200 N 2', (19200, 0, 2)), ('@CFG 115200 O 1', (115200, 2, 1)), ('@CFG 1200 n 1', (1200, 0, 1)), ('@cfg 4800 e 2', (4800, 1, 2)),
            ('@CFG   38400 \t O   2  ', (38400, 2, 2)), ('@CFG 9600 E 1\r', None), ('@CFG 009600 E 1', (9600, 1, 1))]
    bad = [('@CFG', 1), ('@CFG ', 1), ('@CFG 9600', 1), ('@CFG 9600 E', 1), ('@CFG 9600 E 1 x', 1), ('@CFG 9600 E 12', 4), ('@CFG 9600 E 1.5', 4), ('@CFG 9600 E 3', 4), ('@CFG 9600 X 1', 3),
           ('@CFG 9600 EVEN 1', 3), ('@CFG 9600 E1', 3), ('@CFG 1199 E 1', 2), ('@CFG 115201 E 1', 2), ('@CFG 0 E 1', 2), ('@CFG 99999999999999 E 1', 2), ('@CFG 4294976896 E 1', 2), ('@CFG 18446744073709561216 E 1', 2), ('@CFG 99999999999999999999999999 E 1', 2), ('@CFG 4294976896 E 1', 2), ('@CFG 18446744073709561216 E 1', 2), ('@CFG 99999999999999999999999999 E 1', 2), ('@CFG abc E 1', 1), ('@CFG -9600 E 1', 1),
           ('@CFG9600 E 1', 1), ('@CFGX 9600 E 1', 1), ('CFG 9600 E 1', 1), ('', 1), ('@CFG 9600 E 1\r', 1)]
    out = run(exe, ['cfg ' + g[0] for g in good if g[1] is not None] + ['cfg ' + b[0] for b in bad if '\r' not in b[0]])
    n = 0
    for text, want in good:
        if want is None: continue
        assert out[n] == 'CFG 0 %d %d %d' % want, (text, out[n])
        n += 1
    for text, rc in bad:
        if '\r' in text: continue
        assert out[n] == f'CFG {rc}', (text, out[n])
        n += 1


def commands(exe):
    A = lambda *chunks: run(exe, ['cmdinit'] + [f'cmd {hx(c)}' for c in chunks])
    assert A(b'?') == ['KEY 3f']
    assert A(b'?\r\n') == ['KEY 3f']                                                    # a terminal sends the key and the line end
    assert A(b'T') == ['KEY 54'] and A(b'\r\n\r\n') == []
    assert A(b'@CFG 19200 E 1\n') == ['CFGOK 19200 1 1'] and A(b'@CFG 19200 E 1\r\n') == ['CFGOK 19200 1 1', ]
    assert A(b'@CFG 19200 E 1\r\n') == ['CFGOK 19200 1 1']
    assert A(b'@CFG 9', b'600 N', b' 2', b'\n') == ['CFGOK 9600 0 2']                  # split over several packets
    assert A(b'@CFG 9600 E 1\n', b'T', b'@CFG 4800 O 2\n', b'?') == ['CFGOK 9600 1 1', 'KEY 54', 'CFGOK 4800 2 2', 'KEY 3f']
    assert A(b'@CFG 100 E 1\n') == ['CFGERR 2'] and A(b'@CFG 9600 E 7\n') == ['CFGERR 4'] and A(b'@CFG\n') == ['CFGERR 1']
    assert A(b'@FOO\n') == ['UNKNOWN'] and A(b'@\n') == ['UNKNOWN'] and A(b'@CFGX\n') == ['UNKNOWN']
    # a line that is too long or contains binary junk is refused as a whole and the parser recovers
    assert A(b'@CFG 9600 E 1' + b' ' * 80 + b'\n', b'?') == ['CFGERR 1', 'KEY 3f']
    assert A(b'@CFG 9600 E 1' + b' ' * 50 + b'\n') == ['CFGOK 9600 1 1']                 # 63 characters (RT_CMD_MAX) still fit
    assert A(b'@CFG 9600 E 1' + b' ' * 51 + b'\n') == ['CFGERR 1']                          # 64 do not
    assert A(b'@CFG 9600 E 1\x00\n') == ['CFGERR 1'] and A(b'@CFG 9600 E 1\x7f\n') == ['CFGERR 1']   # binary junk: a NUL would end the string and hide the rest
    assert A(b'@CFG 9600 E 1' + b' ' * 80 + b'\n@CFG 4800 N 1\n') == ['CFGERR 1', 'CFGOK 4800 0 1']   # the refusal does not leak into the next line
    assert A(b'@CFG 9600 \x00\xff\x01 E 1\n', b'T') == ['CFGERR 1', 'KEY 54']
    A(bytes(range(256)))                                                                 # every byte value in a row must not crash (ASan)
    assert A(b'@CFG 9600 E 1\n@CFG 4800 N 1\n') == ['CFGOK 9600 1 1', 'CFGOK 4800 0 1']
    # junk, then a valid line, never leaves the parser stuck in the collecting state
    assert A(bytes(range(1, 256)), b'\n', b'?') [-1] == 'KEY 3f'


# ------------------------------------------------------------------------------------------------------------------------------------------ identity, guard, divisor
def identity(exe):
    uid = bytes(range(16))
    out = run(exe, [f'serial {uid.hex()}', 'serial ' + '00' * 16, 'serial ' + 'ff' * 16, 'serial ' + '00' * 15 + '01', 'serial ' + 'ff' * 15 + 'fe', 'serial ' + 'a5' * 16])
    assert out == ['SERIAL 1 000102030405060708090A0B0C0D0E0F', 'SERIAL 0 RTUTAP-00000000', 'SERIAL 0 RTUTAP-00000000', 'SERIAL 1 00000000000000000000000000000001',
                   'SERIAL 1 FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFE', 'SERIAL 1 ' + 'A5' * 16], out
    # the guard: only a clean control register (no PG / SER / MER / BER / OPTPG / OPTER, no OPTWRE, no READ in flight) and an idle controller; LOCK (bit 7) and STRT-free values pass
    refused = {0, 1, 2, 3, 4, 5, 6, 9, 14, 15}                                         # PG SER MER BER OPTPG OPTER STRT OPTWRE READ FASTPG
    cases = {(1 << b, 0): int(b not in refused) for b in range(32)}                      # LOCK (7), EOPIE, ERRIE, ... pass
    cases.update({(0, 0): 1, (0x80, 0): 1, (0x80, 1): 0, (0, 1): 0, (0x80, 0x20): 1, (0, 0xFFFFFFFE): 1, (0xFFFFFFFF, 0): 0})
    out = run(exe, [f"guard {c:x} {s:x}" for c, s in cases])
    assert out == [f"GUARD {v}" for v in cases.values()], out


def divisor(exe):
    clk = 100_000_000
    bauds = list(range(1200, 115201))
    out = run(exe, [f'inc {b} {clk}' for b in bauds] + [f'inc 9600 {c}' for c in (12_000_000, 48_000_000)])
    worst = 0.0
    for b, l in zip(bauds, out):
        inc = int(l.split()[1])
        assert inc == round(16 * b * (1 << 32) / clk), (b, inc)
        worst = max(worst, abs(inc * clk / (1 << 32) / 16 / b - 1))
    assert worst < 1e-5, worst                                                          # the requirement is 0.5 %: the divisor adds < 0.001 %
    assert [int(l.split()[1]) for l in out[-2:]] == [round(16 * 9600 * (1 << 32) / c) for c in (12_000_000, 48_000_000)]


SUBTESTS = [framer, line_coding, cfg, commands, identity, divisor]


def usb_logic(exe):
    for t in SUBTESTS:
        t(exe)


def first_failure(exe):
    """name of the first sub-test that fails, or None (used by the mutation check to record what caught a mutant)"""
    for t in SUBTESTS:
        try:
            t(exe)
        except (AssertionError, subprocess.CalledProcessError):
            return t.__name__
    return None


# ------------------------------------------------------------------------------------------------------------------------------------------ mutants
MUTANTS = [
    ('idle_compare_strict', 'elapsed >= 0 && (uint32_t)elapsed >= f->idle_us', 'elapsed >= 0 && (uint32_t)elapsed > f->idle_us'),
    ('idle_ignores_sign', 'elapsed >= 0 && (uint32_t)elapsed >= f->idle_us', '(uint32_t)elapsed >= f->idle_us'),
    ('idle_unsigned_clock', 'int32_t elapsed = (int32_t)(now_us - f->last_us);', 'int32_t elapsed = now_us >= f->last_us ? (int32_t)(now_us - f->last_us) : 0x7FFFFFFF;'),
    ('last_stamp_only_first_chunk', '    f->last_us = now_us;\n    if (f->cur_n >= RT_UF_FRAME_MAX)', '    if (!f->cur_n || k == 0) f->last_us = now_us;\n    if (f->cur_n >= RT_UF_FRAME_MAX)'),
    ('frame_limit_off_by_one', 'if (f->cur_n >= RT_UF_FRAME_MAX) uf_close(f, 1);', 'if (f->cur_n > RT_UF_FRAME_MAX) uf_close(f, 1);'),
    ('room_ignores_fill', 'return f->ready >= RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX - f->cur_n;', 'return f->ready >= RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX;'),
    ('queue_never_full', 'return f->ready >= RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX - f->cur_n;', 'return RT_UF_FRAME_MAX - f->cur_n;'),
    ('queue_full_one_late', 'return f->ready >= RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX - f->cur_n;', 'return f->ready > RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX - f->cur_n;'),
    ('release_keeps_frame', '  f->rd = (f->rd + 1u) % RT_UF_SLOTS;\n  f->ready--;', '  f->ready--;'),
    ('release_ring_wrap', '  f->rd = (f->rd + 1u) % RT_UF_SLOTS;\n  f->ready--;', '  f->rd = (f->rd + 1u) % (RT_UF_SLOTS - 1u);\n  f->ready--;'),
    ('reset_keeps_frames', '  f->rd = 0;\n  f->ready = 0;\n  f->cur_n = 0;\n  f->stalled = 0;', '  f->rd = 0;\n  f->cur_n = 0;\n  f->stalled = 0;'),
    ('reset_not_counted', '  f->discarded_frames += f->ready + (f->cur_n ? 1u : 0u);', '  f->discarded_frames += f->ready;'),
    ('stall_counted_every_pass', 'if (s && !f->stalled) f->stalls++;', 'if (s) f->stalls++;'),
    ('stall_never_counted', 'if (s && !f->stalled) f->stalls++;', 'if (0) f->stalls++;'),
    ('close_loses_length', 'f->len[(f->rd + f->ready) % RT_UF_SLOTS] = (uint16_t)f->cur_n;', 'f->len[(f->rd + f->ready) % RT_UF_SLOTS] = (uint16_t)(f->cur_n & 0x7F);'),
    ('put_ignores_room', 'unsigned k = n - taken < room ? n - taken : room;', 'unsigned k = n - taken;'),
    ('lc_parity_swapped', 'case 1: par = 2u; break; case 2: par = 1u; break;', 'case 1: par = 1u; break; case 2: par = 2u; break;'),
    ('lc_accepts_7_bits', 'if (data_bits != 8u) return 0;', 'if (data_bits != 8u && data_bits != 7u) return 0;'),
    ('lc_accepts_1_5_stop', 'switch (stop_bits) { case 0: stop = 1u; break; case 2: stop = 2u; break; default: return 0; }', 'switch (stop_bits) { case 0: stop = 1u; break; case 1: stop = 1u; break; case 2: stop = 2u; break; default: return 0; }'),
    ('lc_accepts_mark', 'case 0: par = 0u; break;', 'case 0: par = 0u; break; case 3: par = 1u; break;'),
    ('lc_baud_min_open', 'bit_rate < RT_BAUD_MIN', 'bit_rate <= RT_BAUD_MIN'),
    ('lc_baud_max_open', 'bit_rate > RT_BAUD_MAX', 'bit_rate >= RT_BAUD_MAX'),
    ('lc_baud_min_loose', 'bit_rate < RT_BAUD_MIN', 'bit_rate < RT_BAUD_MIN - 1u'),
    ('lc_baud_max_loose', 'bit_rate > RT_BAUD_MAX', 'bit_rate > RT_BAUD_MAX + 1u'),
    ('lc_out_written_on_refusal', '  if (data_bits != 8u) return 0;', '  out->baud = bit_rate;\n  if (data_bits != 8u) return 0;'),
    ('cfg_trailing_junk', '  if (*s) return RT_CFG_ERR_SYNTAX;\n  *out = c;', '  *out = c;'),
    ('cfg_stop_prefix', 'if (*s && !is_blank(*s)) return RT_CFG_ERR_STOP;', 'if (0) return RT_CFG_ERR_STOP;'),
    ('cfg_parity_prefix', 'if (*s && !is_blank(*s)) return RT_CFG_ERR_PARITY;', 'if (0) return RT_CFG_ERR_PARITY;'),
    ('cfg_baud_min_open', 'if (baud < RT_BAUD_MIN || baud > RT_BAUD_MAX) return RT_CFG_ERR_BAUD;', 'if (baud <= RT_BAUD_MIN || baud > RT_BAUD_MAX) return RT_CFG_ERR_BAUD;'),
    ('cfg_baud_max_open', 'if (baud < RT_BAUD_MIN || baud > RT_BAUD_MAX) return RT_CFG_ERR_BAUD;', 'if (baud < RT_BAUD_MIN || baud >= RT_BAUD_MAX) return RT_CFG_ERR_BAUD;'),
    ('cfg_parity_odd_even_swapped', "case 'E': c.parity = 1; break; case 'O': c.parity = 2; break;", "case 'E': c.parity = 2; break; case 'O': c.parity = 1; break;"),
    ('cfg_case_sensitive_parity', 'switch (up(*s)) { case', 'switch (*s) { case'),
    ('cfg_no_baud_digits_check', 'if (!digits || (*s && !is_blank(*s))) return RT_CFG_ERR_SYNTAX;', 'if (*s && !is_blank(*s)) return RT_CFG_ERR_SYNTAX;'),
    ('cfg_baud_accumulates_in_32_bits', 'uint64_t baud = 0;', 'uint32_t baud = 0;'),
    ('cfg_baud_not_saturated', 'if (baud < 1000000000u) baud = baud', 'if (1) baud = baud'),
    ('cfg_out_written_on_error', '  c.baud = (uint32_t)baud;\n  while', '  out->baud = (uint32_t)baud;\n  c.baud = (uint32_t)baud;\n  while'),
    ('cfg_prefix_not_checked', '  if (!has_cfg_prefix(s)) return RT_CFG_ERR_SYNTAX;\n  s += 4;', '  s += 4;'),
    ('cmd_cr_is_a_key', "if (b == '\\r' || b == '\\n') return RT_CMD_NONE;\n    if (b == '@')", "if (b == '@')"),
    ('cmd_limit_off_by_one', 'c->n >= RT_CMD_MAX ||', 'c->n > RT_CMD_MAX ||'),
    ('cmd_no_limit', 'c->n >= RT_CMD_MAX ||', ''),
    ('cmd_junk_accepted', "(b < 0x20u && b != '\\t') || b > 0x7Eu", '0'),
    ('cmd_unknown_as_cfg', 'if (!has_cfg_prefix(c->line)) { c->unknown++; return RT_CMD_UNKNOWN; }', ''),
    ('cmd_at_not_collecting', "if (b == '@') { c->collecting = 1;", "if (b == '@' && 0) { c->collecting = 1;"),
    ('uid_all_zero_valid', 'return zero != 16u && ones != 16u;', 'return ones != 16u;'),
    ('uid_all_ff_valid', 'return zero != 16u && ones != 16u;', 'return zero != 16u;'),
    ('uid_any_zero_invalid', 'return zero != 16u && ones != 16u;', 'return zero == 0u && ones != 16u;'),
    ('serial_nibbles_swapped', 'out[2u * i] = hex[uid[i] >> 4]; out[2u * i + 1u] = hex[uid[i] & 15u];', 'out[2u * i] = hex[uid[i] & 15u]; out[2u * i + 1u] = hex[uid[i] >> 4];'),
    ('serial_reversed', 'out[2u * i] = hex[uid[i] >> 4]; out[2u * i + 1u] = hex[uid[i] & 15u];', 'out[2u * i] = hex[uid[15u - i] >> 4]; out[2u * i + 1u] = hex[uid[15u - i] & 15u];'),
    ('serial_lower_case', 'static const char hex[] = "0123456789ABCDEF";', 'static const char hex[] = "0123456789abcdef";'),
    ('guard_ignores_strt', '0x7Fu | (1u << 9)', '0x3Fu | (1u << 9)'),
    ('guard_ignores_opter', '0x7Fu | (1u << 9)', '0x5Fu | (1u << 9)'),
    ('guard_ignores_optpg', '0x7Fu | (1u << 9)', '0x6Fu | (1u << 9)'),
    ('guard_ignores_ber', '0x7Fu | (1u << 9)', '0x77u | (1u << 9)'),
    ('guard_ignores_mer', '0x7Fu | (1u << 9)', '0x7Bu | (1u << 9)'),
    ('guard_ignores_ser', '0x7Fu | (1u << 9)', '0x7Du | (1u << 9)'),
    ('guard_ignores_pg', '0x7Fu | (1u << 9)', '0x7Eu | (1u << 9)'),
    ('guard_ignores_optwre', '0x7Fu | (1u << 9) | (1u << 14)', '0x7Fu | (1u << 14)'),
    ('guard_ignores_read', '(1u << 9) | (1u << 14) | (1u << 15)', '(1u << 9) | (1u << 15)'),
    ('guard_ignores_fastpg', '(1u << 14) | (1u << 15)', '(1u << 14)'),
    ('guard_busy_ignored', '(sr & 1u) == 0u', '(sr & 0u) == 0u'),
    ('guard_rejects_locked', '0x7Fu | (1u << 9)', '0xFFu | (1u << 9)'),
    ('baud_inc_truncates', '+ clk_hz / 2u) / clk_hz', '+ 0u) / clk_hz'),
    ('baud_inc_not_16x', '(uint64_t)16u * baud << 32', '(uint64_t)8u * baud << 32'),
    ('line_cfg_stop_bit', '(c->stop == 2u ? 4u : 0u)', '(c->stop == 2u ? 2u : 0u)'),
    ('char_bits_no_parity', '(c->parity ? 1u : 0u)', '0u'),
    ('buscfg_equal_ignores_stop', 'a->parity == b->parity && a->stop == b->stop', 'a->parity == b->parity'),
]


def mutants(verbose=False, table=False):
    src = open(os.path.join(SRC, 'rtutap_usb.c'), encoding='utf-8').read()
    survived, caught = [], []
    for name, old, new in MUTANTS:
        assert src.count(old) == 1, f'mutant {name}: pattern found {src.count(old)} times'
        root = tempfile.mkdtemp(prefix='rtmut_')
        os.makedirs(os.path.join(root, 'src'))
        shutil.copy(os.path.join(SRC, 'rtutap_usb.h'), os.path.join(root, 'src'))
        open(os.path.join(root, 'src', 'rtutap_usb.c'), 'w', encoding='utf-8', newline='\n').write(src.replace(old, new))
        try:
            exe = build(os.path.join(root, 'src'))
        except subprocess.CalledProcessError:
            survived.append(name + ' (does not compile: fix the mutant)')
            continue
        by = first_failure(exe)
        shutil.rmtree(root, ignore_errors=True)
        if by is None:
            survived.append(name)
        else:
            caught.append((name, by))
            if verbose: print(f'  caught: {name} (by {by})')
    if table:
        print('| mutant | caught by |')
        print('|---|---|')
        for n, b in caught:
            print(f'| `{n}` | `{b}` |')
    assert not survived, f'mutants that survived: {survived}'
    print(f'rtutap_usb: all {len(MUTANTS)} mutants caught')


if __name__ == '__main__':
    exe = build()
    usb_logic(exe)
    print('rtutap_usb: all tests passed')
    if '--mutants' in sys.argv:
        mutants(verbose=True, table='--table' in sys.argv)
