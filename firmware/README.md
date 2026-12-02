# Firmware

Three generations of firmware are kept here. **Only `securesram_puf/` speaks the
protocol the dashboard uses.**

| Folder | Status | Target | Protocol |
|---|---|---|---|
| [`securesram_puf/`](securesram_puf/) | **Current, flashed on the Uno (Phase 1)** | Arduino Uno R3, ATmega328P @ 16 MHz | 115200 8N1 · host sends `D` · reply `SRAM` + 2048 B + `END!` |
| [`avr-gcc/`](avr-gcc/) | Earlier bare-metal build (Makefile) | Uno self-test, Phase 2 controller, Phase 4 bare-chip dumper | 250000 8N1 · `A5 5A C3 3C` framing with reset flags, temperature, checksum |
| [`arduino-ide/`](arduino-ide/) | Arduino IDE builds of the `avr-gcc/` Uno self-test and controller | Arduino Uno R3 | same as `avr-gcc/` |

## Current dumper: `securesram_puf/`

`sram_dump.S` runs in the `.init3` section: after the stack pointer is set, and
before the C runtime copies `.data` or clears `.bss`. It uses registers only (no
stack, no `call`, no SRAM writes), so the power-up contents of SRAM
`0x0100–0x08FF` are read without being disturbed, and can be re-read any number of
times until the next power cycle. `securesram_puf.ino` contains empty
`setup()`/`loop()` only so the Arduino IDE links the sketch; they never run.

### Flashing (Arduino IDE)

1. **Remove** the 10 µF RESET→GND capacitor (the bootloader needs auto-reset to upload).
2. Open `securesram_puf/securesram_puf.ino`, board **Arduino Uno**, upload.
3. **Refit** the 10 µF capacitor between RESET and GND. It blocks the DTR auto-reset,
   so opening the serial port does not reboot the chip.
4. Close the Serial Monitor before you use the dashboard.

UART: `UBRR = 16` with U2X gives 117647 baud (2.1% error), which a 115200 host reads
reliably.

## Phase 2 and Phase 4 (`avr-gcc/`)

* `firmware/controller/controller.c`: the Uno as a capture controller. It switches
  up to 5 DUTs through MOSFET gates (D2–D6), receives each DUT's dump on a soft-UART
  (D8–D12), and streams the frames to the PC.
* `firmware/dut/dut_dumper.c`: for the **5 bare ATmega328P-PU chips** (8 MHz internal
  RC), flashed through Uno-as-ISP. It is not for the Uno.
* `make check` fails the build if a dumper touches the stack.

See [`avr-gcc/README.md`](avr-gcc/README.md) for build, flash and self-test steps.
The dashboard does not yet read this framing; that comes in Phase 2.
