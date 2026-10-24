"""baud_inc for baud_gen (and, later, the host / firmware): round(16 * baud * 2^ACC_W / CLK_HZ)."""

OVERSAMPLE = 16


def baud_inc(clk_hz, baud, acc_w=32):
    inc = round(OVERSAMPLE * baud * (1 << acc_w) / clk_hz)
    assert 0 < inc < (1 << acc_w), f"baud_inc {inc} does not fit {acc_w} bits (clk {clk_hz}, baud {baud})"
    return inc


def ideal_tick_clocks(clk_hz, baud):
    """Ideal clocks between two tick16 pulses."""
    return clk_hz / (OVERSAMPLE * baud)
