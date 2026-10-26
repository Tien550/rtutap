# Licence of the AG32 / AgRV example files (open question, not sent)

Status 2026-10-26. What was checked in the local installation and what could not be:

| Material | Evidence found | Conclusion |
|---|---|---|
| `ahb2apb.v` (AHB to APB bridge; our copies in `platform/ag32/rtutap_sniff/logic/` and the trials are byte-identical to `platforms/AgRV/examples/ahb_slave/logic/ahb2apb.v`) | the AgRV PlatformIO platform declares `"license": "Apache-2.0"` in `platforms/AgRV/platform.json` (homepage `https://www.alta-gate.com`); the example file has **no header**; no `LICENSE` file in the platform or in `packages/framework-agrv_sdk`; no licence text in `README.txt`, `INSTALL.txt`, `RELEASE.txt` of the distribution | treated as Apache-2.0 (notice header and `LICENSES/Apache-2.0.txt` in the repository); **the vendor has not confirmed that the example files fall under that declaration** |
| TinyUSB (`usb_descriptors.c`, `tusb_config.h` derived from the example) | MIT headers in the files, `packages/framework-agrv_tinyusb/LICENSE` (MIT, Copyright 2018 hathach) | fine, notices kept |
| AG32 SDK headers and sources used at build time (`system.h`, `uart.h`, `flash.h`, ...) | not copied into the repository | no redistribution, nothing to license |

## Options (owner's decision; the work is on hold)
1. **Keep as is** (declared Apache-2.0, notices in place). Residual risk: the declaration of the platform may not cover the example files.
2. **Ask the vendor** (draft below) and keep the answer in `THIRD_PARTY.md`.
3. **Replace the bridge** by an own AHB-lite to APB bridge. It is a small block, but it sits between the CPU and every register of the core: it needs its own testbench and mutation check (the platform wrapper tests already cover the register access), the synthesis gates again (LUT4 <= 1478, Fmax >= 105 MHz on 3 seeds) and a bench run. Estimated effort: about a day. Not recommended unless the vendor answers that the files are not free to use.

## Draft question to the vendor (English)
> Subject: Licence of the example files in the AgRV PlatformIO platform
>
> We are publishing an open-source project (MIT licence) for the AG32VF303 that contains a copy of `ahb2apb.v` from `platforms/AgRV/examples/ahb_slave/logic/` and a USB descriptor derived from the TinyUSB example. The platform declares `"license": "Apache-2.0"` in `platform.json`, but the example files carry no licence header and the SDK package has no LICENSE file.
> 1. Are the example sources (for example `ahb2apb.v`) licensed under Apache-2.0 as declared by `platform.json`?
> 2. May we redistribute unmodified copies of such example files in a public repository, with the Apache-2.0 notice we add as a header?
> 3. Is there anything in the licence of the SDK or the datasheet that restricts publishing a project that builds with the SDK (without including the SDK)?
> Thank you. Project: https://github.com/Tien550/rtutap
