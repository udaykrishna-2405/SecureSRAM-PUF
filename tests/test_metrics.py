import numpy as np
import pytest

from puf import metrics as M
from puf import serial_io
from puf.storage import Enrollment, Storage
from puf.synthetic import SyntheticDevice, device_with_fhw, random_dump


# ----------------------------------------------------------------- bits
def test_bytes_to_bits_skips_top_and_is_msb_first():
    raw = bytes([0b10000001, 0xFF, 0x00, 0xAA])
    bits = M.bytes_to_bits(raw, skip_top=2)
    assert bits.tolist() == [1, 0, 0, 0, 0, 0, 0, 1] + [1] * 8


def test_bytes_to_bits_default_skip_gives_16128_bits():
    assert M.bytes_to_bits(bytes(2048)).size == (2048 - 32) * 8


def test_bytes_to_bits_rejects_bad_skip():
    with pytest.raises(ValueError):
        M.bytes_to_bits(bytes(4), skip_top=4)


def test_pack_unpack_roundtrip():
    bits = np.random.default_rng(0).integers(0, 2, 1003).astype(np.uint8)
    assert np.array_equal(M.unpack_bits(M.pack_bits(bits), bits.size), bits)


# ------------------------------------------------------------- distance
def test_hamming_distance_basic_and_masked():
    a = np.array([0, 1, 1, 0, 1])
    b = np.array([1, 1, 0, 0, 0])
    assert M.hamming_distance(a, b) == 3
    mask = np.array([True, True, False, False, False])
    assert M.hamming_distance(a, b, mask) == 1
    assert M.fractional_hd(a, b) == pytest.approx(0.6)
    assert M.fractional_hd(a, b, mask) == pytest.approx(0.5)


def test_hamming_distance_shape_mismatch():
    with pytest.raises(ValueError):
        M.hamming_distance(np.zeros(3), np.zeros(4))


def test_fractional_hd_empty_mask():
    with pytest.raises(ValueError):
        M.fractional_hd(np.zeros(3), np.ones(3), np.zeros(3, bool))


def test_fractional_hw():
    assert M.fractional_hw(np.array([1, 0, 1, 1])) == pytest.approx(0.75)
    assert M.fractional_hw_per_row(np.array([[1, 1], [0, 1]])).tolist() == [1.0, 0.5]
    with pytest.raises(ValueError):
        M.fractional_hw(np.array([]))


def test_pairwise_matches_brute_force():
    stack = np.random.default_rng(1).integers(0, 2, (6, 257)).astype(np.uint8)
    brute = [M.fractional_hd(stack[i], stack[j]) for i in range(6) for j in range(i + 1, 6)]
    assert np.allclose(M.pairwise_fractional_hd(stack), brute)
    assert M.pairwise_fractional_hd(stack[:1]).size == 0


def test_hd_to_reference_with_mask():
    stack = np.array([[0, 0, 1, 1], [1, 0, 1, 0]])
    ref = np.array([0, 0, 1, 1])
    assert M.hd_to_reference(stack, ref).tolist() == [0.0, 0.5]
    mask = np.array([True, True, True, False])
    assert np.allclose(M.hd_to_reference(stack, ref, mask), [0.0, 1 / 3])


# ------------------------------------------------------------ stability
STACK = np.array([
    [0, 1, 1, 0, 1],
    [0, 1, 0, 0, 1],
    [0, 1, 1, 1, 1],
])


def test_bit_probabilities_and_majority():
    assert np.allclose(M.bit_probabilities(STACK), [0, 1, 2 / 3, 1 / 3, 1])
    assert M.majority_vote(STACK).tolist() == [0, 1, 1, 0, 1]


def test_majority_tie_resolves_to_zero():
    assert M.majority_vote(np.array([[1], [0]])).tolist() == [0]


def test_stability_mask_and_breakdown():
    assert M.stability_mask(STACK).tolist() == [True, True, False, False, True]
    b = M.stability_breakdown(STACK)
    assert b["stable0"] == pytest.approx(0.2)
    assert b["stable1"] == pytest.approx(0.4)
    assert b["unstable"] == pytest.approx(0.4)
    assert sum(b.values()) == pytest.approx(1.0)


def test_convergence_curve():
    # bit2 flips at k=2, bit3 flips at k=3
    assert np.allclose(M.convergence_curve(STACK), [1.0, 0.8, 0.6])


def test_convergence_is_monotone_on_synthetic():
    dev = SyntheticDevice("conv", rng=np.random.default_rng(0))
    stack = M.stack_bits([dev.power_up() for _ in range(15)])
    c = M.convergence_curve(stack)
    assert c[0] == 1.0 and np.all(np.diff(c) <= 0)
    assert 0.85 < c[-1] < 0.93  # ~10 % noisy cells


# ----------------------------------------------------------- uniqueness
def test_inter_device_matrix_and_uniqueness():
    refs = [np.array([0, 0, 0, 0]), np.array([1, 1, 0, 0]), np.array([1, 1, 1, 1])]
    d = M.inter_device_hd_matrix(refs)
    assert np.allclose(d, [[0, .5, 1], [.5, 0, .5], [1, .5, 0]])
    assert M.uniqueness(refs) == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        M.uniqueness(refs[:1])


def test_uniqueness_of_random_devices_near_half():
    refs = [M.majority_vote(M.stack_bits([SyntheticDevice(f"D{i}").power_up()
                                          for _ in range(5)])) for i in range(5)]
    assert M.uniqueness(refs) == pytest.approx(0.5, abs=0.02)


# ------------------------------------------------------- authentication
def _enroll(dev, n=10):
    stack = M.stack_bits([dev.power_up() for _ in range(n)])
    return M.majority_vote(stack), M.stability_mask(stack)


def test_authenticate_threshold_boundary():
    ref = np.zeros(10, np.uint8)
    mask = np.ones(10, bool)
    resp = ref.copy()
    resp[0] = 1
    res = M.authenticate(resp, ref, mask, threshold_pct=10)
    assert res.n_diff == 1 and res.n_compared == 10 and res.hd_pct == pytest.approx(10)
    assert res.accepted  # <= threshold accepts
    assert not M.authenticate(resp, ref, mask, threshold_pct=9).accepted


def test_authenticate_empty_mask():
    with pytest.raises(ValueError):
        M.authenticate(np.zeros(4), np.zeros(4), np.zeros(4, bool), 10)


def test_genuine_accept_counterfeit_and_clone_reject():
    dev = SyntheticDevice("UNO-01", rng=np.random.default_rng(7))
    ref, mask = _enroll(dev)
    genuine = M.authenticate(M.bytes_to_bits(dev.power_up()), ref, mask, 10)
    fake = M.authenticate(M.bytes_to_bits(random_dump(np.random.default_rng(1))), ref, mask, 10)
    other = M.authenticate(M.bytes_to_bits(SyntheticDevice("OTHER").power_up()), ref, mask, 10)
    assert genuine.accepted and genuine.hd_pct < 2
    assert not fake.accepted and fake.hd_pct == pytest.approx(50, abs=3)
    assert not other.accepted and other.hd_pct == pytest.approx(50, abs=3)


def test_device_with_fhw_matches_target_bias():
    dev = device_with_fhw(0.24, seed=5, rng=np.random.default_rng(0))
    assert M.fractional_hw(M.bytes_to_bits(dev.power_up())) == pytest.approx(0.24, abs=0.015)
    with pytest.raises(ValueError):
        device_with_fhw(1.0)


def test_biased_different_chip_rejected_at_expected_hd():
    # Two independent chips with P(1)=p differ in 2p(1-p) of bits: ~36.5 % at p=0.24.
    enrolled = device_with_fhw(0.24, seed=1, rng=np.random.default_rng(1))
    ref, mask = _enroll(enrolled)
    genuine = M.authenticate(M.bytes_to_bits(enrolled.power_up()), ref, mask, 10)
    other = M.authenticate(M.bytes_to_bits(device_with_fhw(0.24, seed=2).power_up()),
                           ref, mask, 10)
    assert genuine.accepted
    assert not other.accepted
    assert other.hd_pct == pytest.approx(100 * 2 * 0.24 * 0.76, abs=2.5)


def test_missed_power_off_detection():
    dev = SyntheticDevice("UNO-01", rng=np.random.default_rng(3))
    a = M.bytes_to_bits(dev.power_up())
    b = M.bytes_to_bits(dev.power_up())
    assert M.is_missed_power_off(a, a)[0]
    assert not M.is_missed_power_off(b, a)[0]


# ------------------------------------------------------------ synthetic
def test_synthetic_device_is_deterministic_per_id():
    a = SyntheticDevice("X", noisy_frac=0, residual_flip=0)
    b = SyntheticDevice("X", noisy_frac=0, residual_flip=0)
    assert M.bytes_to_bits(a.power_up()).tolist() == M.bytes_to_bits(b.power_up()).tolist()


def test_synthetic_bias():
    dev = SyntheticDevice("B", bias=0.1)
    assert M.fractional_hw(M.bytes_to_bits(dev.power_up())) == pytest.approx(0.6, abs=0.02)


# --------------------------------------------------------------- serial
def test_parse_frame_ok_and_errors():
    payload = bytes(range(256)) * 8
    assert serial_io.parse_frame(b"SRAM" + payload + b"END!") == payload
    with pytest.raises(serial_io.FrameError):
        serial_io.parse_frame(b"XXXX" + payload + b"END!")
    with pytest.raises(serial_io.FrameError):
        serial_io.parse_frame(b"SRAM" + payload + b"BAD!")
    with pytest.raises(serial_io.FrameError):
        serial_io.parse_frame(b"SRAM" + payload[:-1] + b"END!")


def test_missing_port_gives_friendly_error():
    with pytest.raises(serial_io.CaptureError):
        serial_io.capture_powerup("COM_DOES_NOT_EXIST_99")


# -------------------------------------------------------------- storage
def test_storage_roundtrip(tmp_path):
    s = Storage(tmp_path)
    assert s.list_devices() == []
    p1 = s.save_dump("UNO-01", b"\x01" * 2048, 0.1)
    p2 = s.save_dump("UNO-01", b"\x02" * 2048, 0.2)
    assert (p1.name, p2.name) == ("dump_001.bin", "dump_002.bin")
    assert s.list_devices() == ["UNO-01"]
    assert s.last_dump("UNO-01") == b"\x02" * 2048
    assert set(s.dump_records("UNO-01")) == {"dump_001.bin", "dump_002.bin"}
    e = Enrollment("UNO-01", b"r", b"m", 5, "now", 8, 32)
    s.save_enrollment(e)
    assert s.get_enrollment("UNO-01") == e
    s.log_auth("UNO-01", "live", "hardware", 1.0, 1, 100, 10, "ACCEPT")
    assert s.auth_log(limit=20)[0]["result"] == "ACCEPT"
    with pytest.raises(ValueError):
        s.device_dir("../evil")
