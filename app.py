"""SecureSRAM-PUF live dashboard (Phase 1: single device).

    streamlit run app.py

The serial port is never opened at startup; only inside button handlers,
and serial_io always closes it before returning.
"""
from __future__ import annotations

import io
import json
import math
import os
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from puf import metrics as M
from puf import plots
from puf.serial_io import CaptureError, available_ports, capture_powerup
from puf.storage import Enrollment, Storage, now_iso, valid_device_id
from puf.synthetic import SyntheticDevice, device_with_fhw, random_dump

APP_DIR = Path(__file__).resolve().parent
HOME = Path(os.environ.get("SRAM_PUF_HOME", APP_DIR))
MIN_ENROLL = 5
COUNTDOWN_S = 20

st.set_page_config(page_title="SecureSRAM-PUF", page_icon="🔐", layout="wide")

# ============================================================== sidebar
with st.sidebar:
    st.header("Settings")
    # Enumerating ports does not open them; the port is only opened on button press.
    ports = available_ports()
    names = [p.device for p in ports]
    if "COM3" not in names:
        names.append("COM3")
    default = next((p.device for p in ports if p.is_arduino), "COM3")
    labels = {p.device: f"{p.device} — {p.description}" for p in ports}
    pc1, pc2 = st.columns([5, 1], vertical_alignment="bottom")
    port = pc1.selectbox("Serial port", names, index=names.index(default),
                         accept_new_options=True)
    pc2.button("↻", help="Rescan serial ports", key="rescan")
    if any(p.device == port and p.is_arduino for p in ports):
        st.caption(f"🟢 Detected: {labels[port]}")
    elif port in labels:
        st.caption(f"🟡 {labels[port]} (not recognised as an Arduino)")
    else:
        st.caption(f"🔴 {port} not found. Plug in the Uno, then press ↻")
    if st.button("Test connection", key="test_conn", width="stretch",
                 help="Reads the SRAM twice without saving anything."):
        try:
            with st.spinner(f"Reading {port}…"):
                raw = capture_powerup(port)
            st.success(f"✅ {port} OK: valid {len(raw)}-byte dump, both reads identical. "
                       "(Nothing saved.)")
        except CaptureError as exc:
            st.error(str(exc))
    skip_top = int(st.number_input(
        "Skip top bytes", min_value=0, max_value=256, value=M.DEFAULT_SKIP_TOP, step=1,
        help="Highest SRAM bytes excluded from analysis (bootloader stack may touch them)."))
    threshold = st.slider("Auth threshold (HD % on stable bits)", 1, 25, 10)
    device_id = st.text_input("Device ID", "UNO-01").strip()
    use_synth = st.toggle("Use synthetic data", False,
                          help="Offline demo: virtual chips, stored separately in ./synthetic/")

if not valid_device_id(device_id):
    st.error("Device ID must be 1–32 characters: letters, digits, '-' or '_'.")
    st.stop()

ROOT = HOME / "synthetic" if use_synth else HOME
store = Storage(ROOT)
SOURCE = "synthetic" if use_synth else "hardware"

with st.sidebar:
    st.caption(f"Data folder: `{store.root}`")
    st.caption(f"Analysed bits per dump: {(M.SRAM_BYTES - skip_top) * 8}")


# ============================================================== helpers
def synth_params() -> dict:
    p = ROOT / "synthetic.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


@st.cache_resource
def synth_device(dev_id: str, params_json: str) -> SyntheticDevice:
    # One persistent virtual chip per ID; its RNG keeps advancing across power-ups.
    return SyntheticDevice(dev_id, **json.loads(params_json))


def acquire_powerup() -> bytes:
    """Fresh power-up: serial (read twice, must match) or synthetic chip."""
    if use_synth:
        return synth_device(device_id, json.dumps(synth_params(), sort_keys=True)).power_up()
    return capture_powerup(port, n_reads=2)


@st.cache_data(show_spinner="Loading dumps…", max_entries=64)
def load_stack(root: str, dev_id: str, skip: int, sig: tuple):
    """(file names, (N, n_bits) stack). ``sig`` changes whenever the folder does."""
    s = Storage(root)
    files = s.dump_files(dev_id)
    raws = [p.read_bytes() for p in files]
    return [p.name for p in files], (M.stack_bits(raws, skip) if raws else None)


def get_stack(dev_id: str):
    return load_stack(str(store.root), dev_id, skip_top, store.signature(dev_id))


@st.cache_data(max_entries=32)
def characterize(stack: np.ndarray) -> dict:
    maj = M.majority_vote(stack)
    pair = M.pairwise_fractional_hd(stack)
    return {
        "n": stack.shape[0],
        "fhw": M.fractional_hw_per_row(stack),
        "pair": pair,
        "hd_maj": M.hd_to_reference(stack, maj),
        "hd_first": M.hd_to_reference(stack, stack[0]),
        "p": M.bit_probabilities(stack),
        "conv": M.convergence_curve(stack),
        "stab": M.stability_breakdown(stack),
    }


def charac_figures(stack: np.ndarray, c: dict) -> dict:
    return {
        "fingerprint": plots.fig_bitmap(stack[0], "Fingerprint (first power-up)"),
        "probability": plots.fig_prob_heatmap(c["p"]),
        "convergence": plots.fig_convergence(c["conv"]),
        "intra_hd_hist": plots.fig_hd_histogram(c["pair"]),
        "fhw": plots.fig_line(c["fhw"], "Fractional Hamming weight per power-up",
                              "FHW (%)", ideal=0.5),
        "hd_vs_majority": plots.fig_line(c["hd_maj"], "HD vs majority reference",
                                         "HD (%)"),
    }


@st.cache_data(max_entries=8, show_spinner="Building report…")
def report_html(stack: np.ndarray, dev_id: str) -> str:
    c = characterize(stack)
    figs = charac_figures(stack, c)
    body = "".join(f"<div>{f.to_html(full_html=False, include_plotlyjs=(i == 0))}</div>"
                   for i, f in enumerate(figs.values()))
    return (f"<html><head><meta charset='utf-8'><title>SecureSRAM-PUF report {dev_id}"
            f"</title></head><body><h1>SecureSRAM-PUF characterization: {dev_id}</h1>"
            f"<p>{c['n']} power-ups, {stack.shape[1]} bits analysed, generated "
            f"{now_iso()}</p>{body}</body></html>")


def per_powerup_table(files: list[str], c: dict, records: dict) -> pd.DataFrame:
    return pd.DataFrame({
        "power_up": np.arange(1, c["n"] + 1),
        "file": files,
        "captured_at": [records.get(f, "") for f in files],
        "fhw_pct": np.round(100 * c["fhw"], 4),
        "hd_vs_majority_pct": np.round(100 * c["hd_maj"], 4),
        "hd_vs_first_pct": np.round(100 * c["hd_first"], 4),
        "stable_so_far_pct": np.round(100 * c["conv"], 4),
    })


def flash(kind: str, text: str) -> None:
    st.session_state["flash"] = (kind, text)


def show_flash() -> None:
    msg = st.session_state.get("flash")
    if msg:
        getattr(st, msg[0])(msg[1])


# ============================================================== header
st.title("🔐 SecureSRAM-PUF")
st.caption("Fast-converging SRAM PUF with sequential stability classification · "
           "Phase 1: single ATmega328P (Arduino Uno R3)")
if use_synth:
    st.warning("**SYNTHETIC MODE** — virtual chips, data in `synthetic/`. "
               "Real hardware dumps are untouched.", icon="🧪")

tab_cap, tab_char, tab_auth, tab_multi = st.tabs(
    ["📡 Live capture", "📊 Characterization", "🛡️ Authentication", "🧩 Multi-device"])

# ============================================================== Tab 1
with tab_cap:
    files, stack = get_stack(device_id)
    n_saved = len(files)
    left, right = st.columns([3, 2], gap="large")

    with left:
        st.subheader("Capture a power-up")
        st.markdown(
            "1. **Unplug USB** from the Uno.\n"
            "2. **Wait 20 s** (start the timer →) so the SRAM cells fully discharge.\n"
            "3. **Plug USB back in.**\n"
            "4. Click **Capture power-up**.\n\n"
            "_A software reset is **not** a power-up — always pull the cable._")
        simulate_missed = False
        if use_synth:
            simulate_missed = st.checkbox(
                "Simulate a missed power-off (re-send previous dump)",
                disabled=n_saved == 0)

        if st.button("Capture power-up", type="primary", key="capture", width="stretch"):
            st.session_state.pop("cd_done", None)
            try:
                if simulate_missed:
                    raw = store.last_dump(device_id)
                else:
                    with st.spinner(f"Reading {port if not use_synth else 'virtual chip'} twice…"):
                        raw = acquire_powerup()
            except CaptureError as exc:
                flash("error", f"Capture failed: {exc}")
            else:
                bits = M.bytes_to_bits(raw, skip_top)
                prev = store.last_dump(device_id)
                missed, frac = (M.is_missed_power_off(bits, M.bytes_to_bits(prev, skip_top))
                                if prev is not None else (False, 1.0))
                if missed:
                    flash("warning",
                          f"⚠️ Rejected — differs from the previous dump by only "
                          f"{100 * frac:.3f}% of bits (< {100 * M.MISSED_POWER_OFF_FRAC:.1f}%). "
                          "The board was probably not fully powered off. Unplug for ≥20 s "
                          "and try again. **Not saved.**")
                else:
                    path = store.save_dump(device_id, raw, M.fractional_hw(bits), SOURCE)
                    extra = "" if prev is None else f" · {100 * frac:.2f}% bits differ from previous"
                    flash("success", f"✅ Saved `{path.relative_to(store.root).as_posix()}` · "
                                     f"FHW {100 * M.fractional_hw(bits):.2f}%{extra}")
            files, stack = get_stack(device_id)
            n_saved = len(files)
        show_flash()

    with right:
        st.subheader("Power-off timer")
        active = st.session_state.get("cd_start") is not None

        def countdown() -> None:
            start = st.session_state.get("cd_start")
            if start is None:
                if st.session_state.get("cd_done"):
                    st.success("✅ 20 s elapsed — **plug USB in now**, then click Capture.")
                if st.button("▶ Start 20 s countdown (after unplugging)", key="cd_btn",
                             width="stretch"):
                    st.session_state["cd_start"] = time.time()
                    st.session_state.pop("cd_done", None)
                    st.rerun()
                return
            remaining = COUNTDOWN_S - (time.time() - start)
            if remaining <= 0:
                st.session_state["cd_start"] = None
                st.session_state["cd_done"] = True
                st.rerun()
            st.markdown(f"<div style='font-size:3.2rem;font-weight:700;text-align:center'>"
                        f"⏳ {math.ceil(remaining)} s</div>", unsafe_allow_html=True)
            st.progress(1 - remaining / COUNTDOWN_S, text="Keep the USB cable unplugged…")
            if st.button("Cancel", key="cd_cancel"):
                st.session_state["cd_start"] = None
                st.rerun()

        st.fragment(countdown, run_every=1.0 if active else None)()
        st.metric("Power-ups saved for " + device_id, n_saved)

    if stack is not None:
        st.plotly_chart(plots.fig_bitmap(stack[-1], f"Latest fingerprint — {files[-1]} "
                                                    f"({stack.shape[1]} bits, 128 per row)"),
                        width="stretch", key="cap_bitmap")
    else:
        st.info("No power-ups saved yet for this device.")

# ============================================================== Tab 2
with tab_char:
    files, stack = get_stack(device_id)
    if stack is None:
        st.info(f"No dumps for **{device_id}** yet. Capture some power-ups first"
                + (" or run `python tools/make_synthetic.py`." if use_synth else "."))
    else:
        c = characterize(stack)
        n = c["n"]
        r1 = st.columns(4)
        r1[0].metric("Power-ups N", n)
        r1[1].metric("Mean FHW", f"{100 * c['fhw'].mean():.2f}%",
                     help="Mean fractional Hamming weight. Ideal 50%")
        r1[2].metric("Mean intra-HD",
                     f"{100 * c['pair'].mean():.2f}%" if n > 1 else "—",
                     help="Mean pairwise intra-device HD. Lower is better (reliability). Needs ≥ 2 power-ups.")
        r1[3].metric("Max HD vs majority", f"{100 * c['hd_maj'].max():.2f}%")
        r2 = st.columns(4)
        r2[0].metric("Stable-0 bits", f"{100 * c['stab']['stable0']:.2f}%")
        r2[1].metric("Stable-1 bits", f"{100 * c['stab']['stable1']:.2f}%")
        r2[2].metric("Unstable bits", f"{100 * c['stab']['unstable']:.2f}%")
        r2[3].metric("Bits analysed", f"{stack.shape[1]:,}",
                     help=f"Top {skip_top} bytes excluded")
        if n < 2:
            st.info("Capture at least 2 power-ups to see stability statistics.")

        figs = charac_figures(stack, c)
        names = list(figs)
        for i in range(0, len(names), 2):
            cols = st.columns(2)
            for col, name in zip(cols, names[i:i + 2]):
                col.plotly_chart(figs[name], width="stretch", key=f"char_{name}")

        st.subheader("Download report")
        df = per_powerup_table(files, c, store.dump_records(device_id))
        d1, d2, d3 = st.columns(3)
        d1.download_button("⬇ Per-power-up metrics (CSV)", df.to_csv(index=False),
                           file_name=f"{device_id}_metrics.csv", mime="text/csv",
                           width="stretch")
        d2.download_button("⬇ Interactive charts (HTML)", report_html(stack, device_id),
                           file_name=f"{device_id}_report.html", mime="text/html",
                           width="stretch")
        png_key = ("png", str(store.root), device_id, repr(store.signature(device_id)), skip_top)
        if st.session_state.get("png_key") == png_key:
            d3.download_button("⬇ Charts (PNG zip)", st.session_state["png_zip"],
                               file_name=f"{device_id}_charts.zip",
                               mime="application/zip", width="stretch")
        elif d3.button("Prepare PNG charts", width="stretch"):
            try:
                with st.spinner("Rendering PNGs…"):
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w") as zf:
                        for name, fig in figs.items():
                            zf.writestr(f"{name}.png",
                                        fig.to_image(format="png", width=1100, height=700))
                st.session_state["png_key"], st.session_state["png_zip"] = png_key, buf.getvalue()
                st.rerun()
            except Exception as exc:  # kaleido missing or no Chrome available
                st.warning(f"PNG export unavailable ({exc}). Use the HTML report, or run "
                           "`plotly_get_chrome` once to enable PNG export.")
        with st.expander("Per-power-up table"):
            st.dataframe(df, width="stretch", hide_index=True)

# ============================================================== Tab 3
with tab_auth:
    files, stack = get_stack(device_id)
    enr = store.get_enrollment(device_id)
    st.subheader("1 · Enroll")
    n_avail = len(files)
    ec1, ec2 = st.columns([2, 3])
    with ec1:
        label = "Re-enroll" if enr else "Enroll"
        if st.button(f"{label} {device_id} from {n_avail} saved dumps", key="enroll",
                     disabled=n_avail < MIN_ENROLL, width="stretch", type="primary"):
            ref, mask = M.majority_vote(stack), M.stability_mask(stack)
            store.save_enrollment(Enrollment(device_id, M.pack_bits(ref), M.pack_bits(mask),
                                             n_avail, now_iso(), stack.shape[1], skip_top))
            enr = store.get_enrollment(device_id)
            st.session_state.pop("auth_last", None)
            st.success(f"Enrolled {device_id} from {n_avail} power-ups.")
        if n_avail < MIN_ENROLL:
            st.info(f"Need at least {MIN_ENROLL} saved power-ups to enroll "
                    f"(have {n_avail}).")
    with ec2:
        if enr:
            mask = M.unpack_bits(enr.mask, enr.n_bits).astype(bool)
            st.markdown(
                f"**Enrolled** {enr.created_at} · {enr.n_enroll} power-ups · "
                f"**{int(mask.sum()):,} / {enr.n_bits:,}** stable bits "
                f"({100 * mask.mean():.1f}%) used as the reference · skip-top {enr.skip_top} B")
            if enr.skip_top != skip_top:
                st.warning(f"Enrollment used skip-top = {enr.skip_top}; verification uses the "
                           "enrollment value, not the sidebar.")
        else:
            st.markdown("_Not enrolled yet._ Reference = majority vote; mask = bits with "
                        "P = 0 or P = 1 across every enrollment dump.")

    st.subheader("2 · Verify")
    v1, v2, v3 = st.columns(3)
    attempt = raw = None
    try:
        if v1.button("Verify live power-up", key="v_live", disabled=enr is None,
                     width="stretch", help="Fresh capture; NOT saved as an enrollment dump."):
            with st.spinner("Capturing…"):
                attempt, raw = "live", acquire_powerup()
        if v2.button("Simulate counterfeit", key="v_fake", disabled=enr is None,
                     width="stretch", help="Uniformly random bits."):
            attempt, raw = "counterfeit", random_dump()
        enr_fhw = (float(np.clip(M.fractional_hw(M.unpack_bits(enr.ref, enr.n_bits)),
                                 0.01, 0.99)) if enr else None)
        if v3.button("Simulate different chip", key="v_other", disabled=enr is None,
                     width="stretch",
                     help="A fresh virtual ATmega328P with its own pattern, biased to the "
                          "enrolled chip's FHW"
                          + (f" ({100 * enr_fhw:.1f}%)." if enr_fhw is not None else ".")):
            attempt = "different_chip"
            raw = device_with_fhw(enr_fhw).power_up()
    except CaptureError as exc:
        st.error(f"Capture failed: {exc}")

    if attempt and enr:
        resp = M.bytes_to_bits(raw, enr.skip_top)
        res = M.authenticate(resp, M.unpack_bits(enr.ref, enr.n_bits),
                             M.unpack_bits(enr.mask, enr.n_bits), threshold)
        result = "ACCEPT" if res.accepted else "REJECT"
        src = SOURCE if attempt == "live" else "simulated"
        store.log_auth(device_id, attempt, src, res.hd_pct, res.n_diff, res.n_compared,
                       threshold, result)
        st.session_state["auth_last"] = dict(device=device_id, attempt=attempt, result=result,
                                             hd=res.hd_pct, n_diff=res.n_diff,
                                             n=res.n_compared, thr=threshold)

    last = st.session_state.get("auth_last")
    if last and last["device"] == device_id:
        ok = last["result"] == "ACCEPT"
        color = plots.ACCEPT_COLOR if ok else plots.REJECT_COLOR
        st.markdown(
            f"<div style='background:{color};color:white;border-radius:12px;padding:18px 24px;"
            f"margin:8px 0 16px'><div style='font-size:2.6rem;font-weight:800'>"
            f"{'✅ ACCEPT' if ok else '⛔ REJECT'}</div><div style='font-size:1.15rem'>"
            f"{last['attempt'].replace('_', ' ')} · HD = <b>{last['hd']:.2f}%</b> "
            f"({last['n_diff']:,} of {last['n']:,} stable bits differ) · threshold "
            f"{last['thr']}%</div></div>", unsafe_allow_html=True)

    st.subheader("3 · Audit log")
    recent = store.auth_log(limit=20)
    if recent:
        st.dataframe(pd.DataFrame(recent)[["id", "ts", "device_id", "attempt", "source",
                                           "hd_pct", "n_diff", "n_compared", "threshold",
                                           "result"]].round({"hd_pct": 3}),
                     width="stretch", hide_index=True)
        dev_rows = store.auth_log(device_id=device_id)
        if dev_rows:
            st.plotly_chart(plots.fig_auth_history(dev_rows, threshold), width="stretch",
                            key="auth_hist")
    else:
        st.caption("No authentication attempts logged yet.")

# ============================================================== Tab 4
with tab_multi:
    st.caption("Phase 2 placeholder: five bare ATmega328P chips will be added later.")
    devices = store.list_devices()
    selected = st.multiselect("Devices", devices, default=devices)
    labels, refs, rows = [], [], []
    for d in selected:
        f, s = get_stack(d)
        c = characterize(s)
        labels.append(d)
        refs.append(M.majority_vote(s))
        rows.append({"device": d, "power_ups": c["n"], "type": "stored",
                     "mean_fhw_pct": round(100 * c["fhw"].mean(), 3),
                     "mean_intra_hd_pct": round(100 * c["pair"].mean(), 3) if c["n"] > 1 else None})

    if len(selected) < 2:
        st.info(f"Only {len(selected)} device(s) selected. Uniqueness needs ≥ 2 chips — "
                "until the Phase 2 chips arrive you can add virtual devices.")
        if st.checkbox("Add synthetic devices", value=True, key="md_synth"):
            n_virtual = st.slider("Number of synthetic devices", 1, 8, 4)
            for i in range(1, n_virtual + 1):
                dev = SyntheticDevice(f"VIRTUAL-{i:02d}", rng=np.random.default_rng(i))
                s = M.stack_bits([dev.power_up() for _ in range(MIN_ENROLL)], skip_top)
                labels.append(f"VIRTUAL-{i:02d}")
                refs.append(M.majority_vote(s))
                rows.append({"device": f"VIRTUAL-{i:02d}", "power_ups": MIN_ENROLL,
                             "type": "virtual",
                             "mean_fhw_pct": round(100 * M.fractional_hw(s), 3),
                             "mean_intra_hd_pct": round(100 * M.pairwise_fractional_hd(s).mean(), 3)})

    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    if len(refs) >= 2:
        mat = M.inter_device_hd_matrix(refs)
        u = M.uniqueness(refs)
        intra = [r["mean_intra_hd_pct"] for r in rows if r["mean_intra_hd_pct"] is not None]
        m1, m2, m3 = st.columns(3)
        m1.metric("Uniqueness (mean inter-HD)", f"{100 * u:.2f}%", help="Ideal 50%")
        m2.metric("Devices compared", len(refs))
        m3.metric("Mean intra-HD", f"{np.mean(intra):.2f}%" if intra else "—",
                  help="Should be far below uniqueness")
        st.plotly_chart(plots.fig_inter_matrix(mat, labels), width="stretch", key="inter_mat")
