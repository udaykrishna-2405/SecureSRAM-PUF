# SecureSRAM-PUF — Arduino Uno R3 firmware

## What goes on the Uno, and when

| Phase | Image | Uno's role | RESET 10 uF cap |
|---|---|---|---|
| 1 (now) | `uno_puf.hex` | stand-in DUT, pipeline validation | **fit** while capturing, remove to flash |
| 2 (now) | `controller.hex` | capture controller (final role) | not needed |
| 4 (chips arrive) | ArduinoISP (stock) | programmer for the 5 DUTs | fit while programming |

`dut_dumper.hex` is **not** for the Uno: it is flashed onto the 5 ATmega328P-PU chips in Phase 4.

## Build

```bash
sudo apt install gcc-avr avr-libc binutils-avr avrdude python3-serial
cd firmware && make          # builds all images + verifies dumpers are stack-free
make identify                # Phase 0: signature must be 0x1e950f
```
Clone notes: CH340 boards appear as `/dev/ttyUSB0`, 16U2 boards as `/dev/ttyACM0`
(`make PORT=...`). Old-bootloader clones upload at 57600 (`make UPLOAD_BAUD=57600`).
Prebuilt images are in `firmware/build/` if you flash with avrdude directly.

## Phase 1 — Uno as stand-in DUT

```bash
make flash-selftest                  # cap removed
# fit 10 uF cap RESET->GND, unplug the Uno
python3 ../host/capture_selftest.py --port /dev/ttyUSB0 --count 30 --min-off 10
```
Exit criteria: replug shows `flags=0x01`/`0x05` (PORF) and VALID; reset-button or
no-cap boots show EXTRF and are REJECTED; `reread=ok` and `csum=ok` on every capture;
decide the mask for the top SRAM bytes (constant across captures = bootloader-tainted).
If `flags=0x00` always, the clone's bootloader does not pass reset flags — report it.

## Phase 2 — controller self-tests (no DUTs connected)

```bash
make flash-controller
picocom -b 250000 /dev/ttyUSB0       # or any serial monitor at 250000, newline line ending
```
| Command | Test | Pass |
|---|---|---|
| `?` | firmware + pin map | prints `fw=`, `rst=` |
| `L` | jumper **D1 -> D8**, soft-UART loopback at 19200 | `#LOOP n=2048 err=0 lost=0 PASS` |
| `G` | LEDs (1 kOhm) or multimeter on D2–D6 | exactly one gate ON at a time, 1 s each |
| `P 0 1` / `O` | manual gate | D2 HIGH / all LOW |
| `C 0 2 1000` | capture with no DUT | 2 frames with status `1` (no sync), `#DONE ok=0 fail=2` |

Remove the D1->D8 jumper after `L` (it would load D8 = DUT0's line).
Gate polarity, pin map and timings are set in the configuration block at the top of
`controller.c` (`GATE_ACTIVE_HIGH` must match the MOSFET driver you build).
