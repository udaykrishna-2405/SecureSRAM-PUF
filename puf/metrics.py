"""All PUF math. Pure functions over numpy arrays — no Streamlit, no I/O.

Conventions
-----------
* A *dump* is the raw 2048-byte SRAM image (0x0100-0x08FF).
* ``bytes_to_bits`` drops the top ``skip_top`` bytes (highest addresses, which
  the bootloader stack may touch) and unpacks MSB-first into a uint8 0/1 vector.
* A *stack* is an (N, n_bits) uint8 array: one row per power-up.
* Fractions are returned in [0, 1]; the UI converts to percent.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SRAM_BYTES = 2048
DEFAULT_SKIP_TOP = 32
# A new power-up that differs from the previous one by fewer than this
# fraction of bits almost certainly was not a real power cycle.
MISSED_POWER_OFF_FRAC = 0.002


# --------------------------------------------------------------------------- bits
def bytes_to_bits(raw: bytes, skip_top: int = DEFAULT_SKIP_TOP) -> np.ndarray:
    """Unpack a dump into bits, excluding the top ``skip_top`` bytes."""
    if not 0 <= skip_top < len(raw):
        raise ValueError(f"skip_top must be in [0, {len(raw)}), got {skip_top}")
    data = np.frombuffer(raw, dtype=np.uint8)[: len(raw) - skip_top]
    return np.unpackbits(data)


def stack_bits(raws: list[bytes], skip_top: int = DEFAULT_SKIP_TOP) -> np.ndarray:
    """Stack several dumps into an (N, n_bits) array."""
    if not raws:
        raise ValueError("need at least one dump")
    return np.vstack([bytes_to_bits(r, skip_top) for r in raws])


def pack_bits(bits: np.ndarray) -> bytes:
    """Pack a 0/1 (or bool) vector into bytes for BLOB storage."""
    return np.packbits(np.asarray(bits, dtype=np.uint8)).tobytes()


def unpack_bits(blob: bytes, n_bits: int) -> np.ndarray:
    """Inverse of ``pack_bits``."""
    return np.unpackbits(np.frombuffer(blob, dtype=np.uint8))[:n_bits]


# ------------------------------------------------------------------ distances
def _check_same_shape(a: np.ndarray, b: np.ndarray) -> None:
    if a.shape != b.shape:
        raise ValueError(f"shape mismatch: {a.shape} vs {b.shape}")


def hamming_distance(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> int:
    """Number of differing bits (restricted to ``mask`` if given)."""
    a, b = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    _check_same_shape(a, b)
    diff = a ^ b
    if mask is not None:
        mask = np.asarray(mask, dtype=bool)
        _check_same_shape(a, mask)
        diff &= mask
    return int(diff.sum())


def fractional_hd(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Hamming distance divided by the number of compared bits."""
    n = int(np.asarray(mask, dtype=bool).sum()) if mask is not None else np.asarray(a).size
    if n == 0:
        raise ValueError("no bits to compare")
    return hamming_distance(a, b, mask) / n


def fractional_hw(bits: np.ndarray) -> float:
    """Fraction of ones (ideal 0.5)."""
    bits = np.asarray(bits)
    if bits.size == 0:
        raise ValueError("empty bit vector")
    return float(bits.mean())


def fractional_hw_per_row(stack: np.ndarray) -> np.ndarray:
    return np.asarray(stack, dtype=float).mean(axis=1)


def pairwise_fractional_hd(stack: np.ndarray) -> np.ndarray:
    """Fractional HD for every unordered pair of rows (i < j), length N(N-1)/2."""
    x = np.asarray(stack, dtype=np.float64)
    n, n_bits = x.shape
    if n < 2:
        return np.empty(0)
    w = x.sum(axis=1)
    # |a xor b| = |a| + |b| - 2 a.b
    d = (w[:, None] + w[None, :] - 2.0 * (x @ x.T)) / n_bits
    iu = np.triu_indices(n, k=1)
    return np.rint(d[iu] * n_bits) / n_bits


def hd_to_reference(stack: np.ndarray, ref: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    """Fractional HD of every row against ``ref``."""
    stack = np.asarray(stack, dtype=bool)
    ref = np.asarray(ref, dtype=bool)
    diff = stack ^ ref[None, :]
    if mask is None:
        return diff.mean(axis=1)
    mask = np.asarray(mask, dtype=bool)
    n = int(mask.sum())
    if n == 0:
        raise ValueError("no bits to compare")
    return diff[:, mask].sum(axis=1) / n


# ------------------------------------------------------------------ stability
def bit_probabilities(stack: np.ndarray) -> np.ndarray:
    """P(bit = 1) for each bit position across power-ups."""
    return np.asarray(stack, dtype=float).mean(axis=0)


def majority_vote(stack: np.ndarray) -> np.ndarray:
    """Majority-vote reference. Ties (only possible for even N) resolve to 0."""
    return (bit_probabilities(stack) > 0.5).astype(np.uint8)


def stability_mask(stack: np.ndarray) -> np.ndarray:
    """True where a bit never changed across all power-ups (P = 0 or P = 1)."""
    p = bit_probabilities(stack)
    return (p == 0.0) | (p == 1.0)


def stability_breakdown(stack: np.ndarray) -> dict[str, float]:
    """Fractions of stable-0, stable-1 and unstable bits (sum to 1)."""
    p = bit_probabilities(stack)
    s0, s1 = float((p == 0.0).mean()), float((p == 1.0).mean())
    return {"stable0": s0, "stable1": s1, "unstable": 1.0 - s0 - s1}


def convergence_curve(stack: np.ndarray) -> np.ndarray:
    """Element k-1 = fraction of bits that never flipped within the first k power-ups.

    Starts at 1.0 for k = 1 and is non-increasing; it flattens out once the
    unstable-bit population has been fully discovered.
    """
    stack = np.asarray(stack, dtype=bool)
    if stack.shape[0] == 0:
        return np.empty(0)
    flipped = np.logical_or.accumulate(stack != stack[0][None, :], axis=0)
    return 1.0 - flipped.mean(axis=1)


# ---------------------------------------------------------------- uniqueness
def inter_device_hd_matrix(refs: list[np.ndarray] | np.ndarray) -> np.ndarray:
    """Symmetric (M, M) matrix of fractional HD between device references."""
    refs = np.asarray(refs, dtype=np.uint8)
    if refs.ndim != 2:
        raise ValueError("refs must be a list of equal-length bit vectors")
    x = refs.astype(np.float64)
    w = x.sum(axis=1)
    d = (w[:, None] + w[None, :] - 2.0 * (x @ x.T)) / x.shape[1]
    np.fill_diagonal(d, 0.0)
    return d


def uniqueness(refs: list[np.ndarray] | np.ndarray) -> float:
    """Mean pairwise inter-device fractional HD (ideal 0.5). Needs >= 2 devices."""
    d = inter_device_hd_matrix(refs)
    m = d.shape[0]
    if m < 2:
        raise ValueError("uniqueness needs at least 2 devices")
    return float(d[np.triu_indices(m, k=1)].mean())


# ------------------------------------------------------------ authentication
@dataclass(frozen=True)
class AuthResult:
    n_diff: int
    n_compared: int
    threshold_pct: float

    @property
    def hd_pct(self) -> float:
        return 100.0 * self.n_diff / self.n_compared

    @property
    def accepted(self) -> bool:
        return self.hd_pct <= self.threshold_pct


def authenticate(response: np.ndarray, ref: np.ndarray, mask: np.ndarray,
                 threshold_pct: float) -> AuthResult:
    """Compare a response to the enrolled reference on stable bits only."""
    n = int(np.asarray(mask, dtype=bool).sum())
    if n == 0:
        raise ValueError("enrollment has no stable bits")
    return AuthResult(hamming_distance(response, ref, mask), n, float(threshold_pct))


def is_missed_power_off(new: np.ndarray, prev: np.ndarray,
                        min_frac: float = MISSED_POWER_OFF_FRAC) -> tuple[bool, float]:
    """(True, frac) if ``new`` is suspiciously close to ``prev`` (no real power cycle)."""
    frac = fractional_hd(new, prev)
    return frac < min_frac, frac
