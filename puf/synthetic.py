"""Synthetic SRAM PUF model for testing without hardware.

Each device has a random base power-up pattern. A fraction of cells are
"noisy" and settle to 1 with probability ~0.5 on every power-up; the rest are
stable (apart from a tiny residual flip rate). The top bytes are overwritten
with random "bootloader stack" garbage to mimic the real board.
"""
from __future__ import annotations

import hashlib

import numpy as np

from .metrics import DEFAULT_SKIP_TOP, SRAM_BYTES


def seed_from_id(device_id: str) -> int:
    """Deterministic seed so the same device ID is always the same virtual chip."""
    return int.from_bytes(hashlib.sha256(device_id.encode()).digest()[:8], "little")


class SyntheticDevice:
    def __init__(self, seed: int | str, *, n_bytes: int = SRAM_BYTES,
                 noisy_frac: float = 0.10, noisy_p: float = 0.5, bias: float = 0.0,
                 residual_flip: float = 0.0005, stack_bytes: int = DEFAULT_SKIP_TOP,
                 rng: np.random.Generator | None = None):
        if isinstance(seed, str):
            seed = seed_from_id(seed)
        g = np.random.default_rng(seed)
        n_bits = n_bytes * 8
        self.n_bytes = n_bytes
        self.stack_bytes = stack_bytes
        self.residual_flip = residual_flip
        self.base = (g.random(n_bits) < 0.5 + bias).astype(np.uint8)
        self.noisy = g.random(n_bits) < noisy_frac
        # Per-cell P(1) for noisy cells, clustered around noisy_p.
        self.p_noisy = np.clip(g.normal(noisy_p, 0.1, int(self.noisy.sum())), 0.05, 0.95)
        self._rng = rng if rng is not None else np.random.default_rng()

    def power_up(self) -> bytes:
        """One simulated power-up, as a raw 2048-byte dump."""
        r = self._rng
        bits = self.base.copy()
        bits[self.noisy] = (r.random(self.p_noisy.size) < self.p_noisy).astype(np.uint8)
        if self.residual_flip:
            bits ^= (r.random(bits.size) < self.residual_flip).astype(np.uint8)
        raw = bytearray(np.packbits(bits).tobytes())
        if self.stack_bytes:
            raw[-self.stack_bytes:] = r.integers(0, 256, self.stack_bytes, dtype=np.uint8).tobytes()
        return bytes(raw)


def device_with_fhw(fhw: float, seed: int | None = None, **kwargs) -> SyntheticDevice:
    """A fresh virtual chip whose expected fractional HW equals ``fhw``.

    Both the stable base pattern and the noisy cells are centred on ``fhw``, so an
    impostor has the same bias as the enrolled chip and cannot be told apart by
    its Hamming weight alone.
    """
    if not 0.0 < fhw < 1.0:
        raise ValueError(f"fhw must be in (0, 1), got {fhw}")
    if seed is None:
        seed = int(np.random.default_rng().integers(2**63))
    return SyntheticDevice(seed, bias=fhw - 0.5, noisy_p=fhw, **kwargs)


def random_dump(rng: np.random.Generator | None = None, n_bytes: int = SRAM_BYTES) -> bytes:
    """A counterfeit: uniformly random bytes."""
    rng = rng if rng is not None else np.random.default_rng()
    return rng.integers(0, 256, n_bytes, dtype=np.uint8).tobytes()
