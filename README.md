# SecureSRAM-PUF dashboard

Live dashboard for **SecureSRAM-PUF: Fast-Converging SRAM-Based Physical Unclonable
Function with Sequential Stability Classification for Lightweight IoT Device
Authentication**. This is a research prototype.

Phase 1 uses one Arduino Uno R3, and its ATmega328P is the device under test. The
firmware dumps SRAM `0x0100–0x08FF` (2048 bytes) over serial. Everything stays on the
local machine: dumps are stored as `.bin` files and all records go to SQLite. No cloud
services are used.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

`kaleido` is optional and only enables the PNG chart export. If PNG export reports that
Chrome is missing, run `plotly_get_chrome` once. The HTML report works without it.

## Run

```bash
streamlit run app.py
```

Offline, without hardware:

```bash
python tools/make_synthetic.py
streamlit run app.py
```

Then switch on **Use synthetic data** in the sidebar.

Tests:

```bash
pytest
```

## Files

| Path | Purpose |
|---|---|
| `app.py` | Streamlit UI with 4 tabs |
| `puf/metrics.py` | All math as pure functions: HD, FHW, majority, stability mask, convergence, uniqueness, auth |
| `puf/serial_io.py` | Serial capture: DTR/RTS low before `open()`, reads twice, validates header and footer, friendly errors |
| `puf/storage.py` | SQLite (`dumps`, `devices`, `auth_log`) plus `dumps/<device>/dump_NNN.bin` |
| `puf/plots.py` | Plotly figure builders, shared by the UI and the HTML/PNG report |
| `puf/synthetic.py` | Virtual SRAM chip model |
| `tools/make_synthetic.py` | Generates synthetic devices into `synthetic/` |
| `tests/` | pytest: metric unit tests plus an end-to-end `AppTest` run |
| `firmware/` | Arduino/AVR firmware. `firmware/securesram_puf/` is the dumper flashed on the Uno. See [firmware/README.md](firmware/README.md) |

Real data lives in `./dumps/` and `./puf.db`. These are git-ignored on purpose: the
dumps are the chips' PUF fingerprints and must stay secret. Synthetic data lives in `./synthetic/`,
so a demo can never contaminate real measurements.

## Capture procedure (real hardware)

1. Set the sidebar: port `COM3`, device ID `UNO-01`, **Use synthetic data** off.
2. **Unplug the USB cable.** Click **Start 20 s countdown**.
3. When the timer reaches zero, **plug the USB cable back in**.
4. Click **Capture power-up**. The app opens the port with DTR/RTS low, reads the dump
   twice, and saves it only if both reads are valid and identical.
5. Repeat at least 5 times (20 or more is better for characterization).

Rules:

* A software or reset-button reset is **not** a power-up. Always pull the cable.
* If a new dump differs from the previous one by less than 0.2% of bits, it is
  rejected as a **missed power-off** and is not saved.
* Close the Arduino IDE Serial Monitor first. Otherwise the app reports *port busy*.
* The top 32 SRAM bytes, which the bootloader stack may touch, are excluded from all
  analysis. You can change this with *Skip top bytes*.

## Metrics

* **FHW**: fraction of 1-bits. The ideal is 50%.
* **Intra-HD**: HD between power-ups of the same chip. Lower means more reliable.
* **Stable-0 / stable-1 / unstable**: bits with P(1) = 0, P(1) = 1, or anything in between.
* **Convergence**: % of bits that never flipped within the first *k* power-ups. When
  this curve flattens, enough power-ups have been captured to find the unstable cells.
* **Enrollment**: the majority-vote reference plus a mask of bits that were stable in
  *every* enrollment dump. At least 5 dumps are required.
* **Authentication**: HD on stable bits only. The result is ACCEPT if HD ≤ the threshold
  (default 10%).
* **Uniqueness**: mean inter-device HD between majority references. The ideal is 50%.

## 3-minute demo script

**0:00 – Setup (20 s).** Run `streamlit run app.py`. Point out the sidebar: COM3,
skip-top 32 bytes, 10% threshold, device UNO-01.

**0:20 – Live capture (50 s).** On the *Live capture* tab, unplug the Uno and click
**Start 20 s countdown**. While it counts down, explain that the SRAM must lose all its
charge, and that the firmware runs in `.init3` before the C runtime, so the bits are
never written. Plug the Uno in and click **Capture power-up**. Show the 128-bit-wide
fingerprint and the running count.

*If you have no time for a power cycle, use synthetic mode. Also show **Simulate a
missed power-off**, which the app rejects.*

**1:10 – Characterization (50 s).** Read the metric cards: FHW ≈ 50%, intra-HD of a
few %, and about 10% unstable bits. Hover over the P(1) heatmap: the yellow pixels are
the unstable cells. Then show the **convergence curve**: it flattens after a handful of
power-ups, which is the "fast-converging" claim. Download the CSV and HTML report.

**2:00 – Authentication (45 s).** Go to the *Authentication* tab and click **Enroll**.
Point out how many stable bits form the reference. Then click:
* **Verify live power-up**: ACCEPT at about 0–1% HD.
* **Simulate counterfeit**: REJECT at about 50% HD.
* **Simulate different chip**: REJECT. The virtual impostor has the same FHW as the
  enrolled chip, so HD is about 2·p·(1−p): roughly 36% for a chip at FHW 24%, and
  50% only for an unbiased chip.

Show the audit log and the HD chart, where green and red sit on either side of the
threshold line.

**2:45 – Phase 2 (15 s).** On the *Multi-device* tab, show the inter-device HD matrix
and uniqueness ≈ 50%. The virtual devices will be replaced by the 5 bare ATmega328P
chips.
