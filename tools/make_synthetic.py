"""Generate synthetic SRAM PUF dumps so the dashboard can run without hardware.

    python tools/make_synthetic.py                  # 5 devices x 20 power-ups
    python tools/make_synthetic.py --devices 3 --powerups 50 --bias 0.03

Output goes to ./synthetic/ (dumps + puf.db), which the app uses when
"Use synthetic data" is switched on. Real data in ./dumps is never touched.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from puf import metrics as M  # noqa: E402
from puf.storage import Storage  # noqa: E402
from puf.synthetic import SyntheticDevice, seed_from_id  # noqa: E402

PARAMS_FILE = "synthetic.json"


def device_ids(n: int) -> list[str]:
    # First device mirrors the default sidebar ID so the app works out of the box.
    return ["UNO-01"] + [f"SYN-{i:02d}" for i in range(2, n + 1)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "synthetic",
                    help="output root (default ./synthetic)")
    ap.add_argument("--devices", type=int, default=5)
    ap.add_argument("--powerups", type=int, default=20)
    ap.add_argument("--noisy", type=float, default=0.10, help="fraction of noisy cells")
    ap.add_argument("--noisy-p", type=float, default=0.5, help="mean P(1) of noisy cells")
    ap.add_argument("--bias", type=float, default=0.0, help="shift of base P(1) from 0.5")
    ap.add_argument("--seed", type=int, default=1, help="seed for power-up noise")
    ap.add_argument("--append", action="store_true", help="keep existing synthetic data")
    args = ap.parse_args(argv)

    out = args.out.resolve()
    # Only ever wipe a folder this tool created (marked by synthetic.json).
    if out == ROOT or (out.exists() and any(out.iterdir())
                       and not (out / PARAMS_FILE).exists()):
        ap.error(f"refusing to overwrite {out}: not a synthetic data folder")
    if not args.append and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    params = {"noisy_frac": args.noisy, "noisy_p": args.noisy_p, "bias": args.bias}
    (out / PARAMS_FILE).write_text(json.dumps(params, indent=2))

    store = Storage(out)
    for i, dev_id in enumerate(device_ids(args.devices)):
        dev = SyntheticDevice(seed_from_id(dev_id), **params,
                              rng=np.random.default_rng([args.seed, i]))
        for _ in range(args.powerups):
            raw = dev.power_up()
            store.save_dump(dev_id, raw, M.fractional_hw(M.bytes_to_bits(raw)),
                            source="synthetic")
        print(f"{dev_id}: {args.powerups} power-ups -> {store.device_dir(dev_id)}")
    print(f"Done. Database: {store.db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
