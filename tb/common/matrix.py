"""Default test matrix (docs/SPEC.md section 5)."""

CLK_HZ_LIST = (12_000_000, 48_000_000, 100_000_000)
BAUD_LIST = (1200, 9600, 19200, 38400, 115200)


def clk_id(clk_hz):
    """Readable pytest id, e.g. 48MHz."""
    return f"{clk_hz // 1_000_000}MHz"
