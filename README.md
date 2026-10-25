# RTUtap

FPGA-based Modbus RTU bus analyzer and USB–RS485 adapter with hardware frame detection, on-the-fly CRC checking and
microsecond timestamps. Hardware: AGM AG32VF303CCT6 (LQFP-48, RISC-V CPU + FPGA) + external MAX3485.

> Status: **Phase 0 (scaffold).** No RTL yet. Block diagram, usage and CI badge arrive in Phase 8.

- What to build: [docs/SPEC.md](docs/SPEC.md) · design overview: [docs/architecture.md](docs/architecture.md) ·
  event words: [docs/event_format.md](docs/event_format.md) · AG32 platform notes: [docs/ag32/](docs/ag32/)

## Simulation quick start (WSL Ubuntu)

```bash
make check    # toolchain versions
make lint     # verilator -Wall
make test     # cocotb (Icarus + Verilator) + host pytest
make synth    # Yosys LUT4 estimate
```

From Windows: `.\scripts\wsl-make.ps1 test`. Toolchain install and rules: [docs/ag32/SIM_FLOW.md](docs/ag32/SIM_FLOW.md).
