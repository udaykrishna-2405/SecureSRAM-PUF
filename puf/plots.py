"""Plotly figure builders. No Streamlit imports, so they can be reused for reports."""
from __future__ import annotations

import numpy as np
import plotly.graph_objects as go

BITMAP_WIDTH = 128
ACCEPT_COLOR = "#2e9e5b"
REJECT_COLOR = "#d6453d"
# Diverging: stable-0 dark blue, stable-1 dark red, unstable (P~0.5) bright yellow.
PROB_SCALE = [[0.0, "#1f3f8f"], [0.15, "#4f7fd6"], [0.5, "#ffd21f"],
              [0.85, "#d6604d"], [1.0, "#7f1020"]]


def _grid(v: np.ndarray, width: int = BITMAP_WIDTH) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    rows = -(-v.size // width)
    out = np.full(rows * width, np.nan)
    out[: v.size] = v
    return out.reshape(rows, width)


def _bitmap_layout(fig: go.Figure, title: str, rows: int) -> go.Figure:
    fig.update_layout(title=title, margin=dict(l=50, r=20, t=50, b=40),
                      height=max(300, int(rows * 3.6) + 90))
    fig.update_yaxes(autorange="reversed", title="row (128 bits each)")
    fig.update_xaxes(title="bit column", range=[-0.5, BITMAP_WIDTH - 0.5])
    return fig


def fig_bitmap(bits: np.ndarray, title: str = "Fingerprint") -> go.Figure:
    z = _grid(bits)
    fig = go.Figure(go.Heatmap(
        z=z, colorscale=[[0, "#111111"], [1, "#f2f2f2"]], zmin=0, zmax=1,
        showscale=False, hovertemplate="row %{y}, col %{x}: %{z}<extra></extra>"))
    return _bitmap_layout(fig, title, z.shape[0])


def fig_prob_heatmap(p: np.ndarray, title: str = "Per-bit P(bit = 1)") -> go.Figure:
    z = _grid(p)
    fig = go.Figure(go.Heatmap(
        z=z, colorscale=PROB_SCALE, zmin=0, zmax=1,
        colorbar=dict(title="P(1)", tickvals=[0, 0.5, 1],
                      ticktext=["0 stable", "0.5 unstable", "1 stable"]),
        hovertemplate="row %{y}, col %{x}: P(1)=%{z:.2f}<extra></extra>"))
    return _bitmap_layout(fig, title, z.shape[0])


def fig_convergence(curve: np.ndarray) -> go.Figure:
    k = np.arange(1, len(curve) + 1)
    fig = go.Figure(go.Scatter(x=k, y=100 * np.asarray(curve), mode="lines+markers",
                               hovertemplate="k=%{x}: %{y:.2f}%<extra></extra>"))
    fig.update_layout(title="Convergence: bits never flipped in first k power-ups",
                      xaxis_title="power-ups k", yaxis_title="% bits stable so far",
                      margin=dict(l=50, r=20, t=50, b=40))
    return fig


def fig_hd_histogram(hd: np.ndarray, title: str = "Pairwise intra-device HD") -> go.Figure:
    fig = go.Figure(go.Histogram(x=100 * np.asarray(hd), nbinsx=40,
                                 hovertemplate="%{x:.2f}%: %{y} pairs<extra></extra>"))
    fig.update_layout(title=title, xaxis_title="fractional HD (%)", yaxis_title="pairs",
                      bargap=0.05, margin=dict(l=50, r=20, t=50, b=40))
    return fig


def fig_line(values: np.ndarray, title: str, ytitle: str,
             ideal: float | None = None) -> go.Figure:
    x = np.arange(1, len(values) + 1)
    fig = go.Figure(go.Scatter(x=x, y=100 * np.asarray(values), mode="lines+markers",
                               hovertemplate="power-up %{x}: %{y:.3f}%<extra></extra>"))
    if ideal is not None:
        fig.add_hline(y=100 * ideal, line_dash="dash", line_color="gray",
                      annotation_text=f"ideal {100 * ideal:g}%")
    fig.update_layout(title=title, xaxis_title="power-up #", yaxis_title=ytitle,
                      margin=dict(l=50, r=20, t=50, b=40))
    return fig


def fig_auth_history(rows: list[dict], threshold: float) -> go.Figure:
    fig = go.Figure()
    for result, color in (("ACCEPT", ACCEPT_COLOR), ("REJECT", REJECT_COLOR)):
        sel = [r for r in rows if r["result"] == result]
        fig.add_trace(go.Scatter(
            x=[r["id"] for r in sel], y=[r["hd_pct"] for r in sel], mode="markers",
            name=result, marker=dict(color=color, size=10),
            customdata=[[r["attempt"], r["ts"]] for r in sel],
            hovertemplate="#%{x} %{customdata[0]}<br>%{customdata[1]}<br>"
                          "HD %{y:.2f}%<extra></extra>"))
    fig.add_hline(y=threshold, line_dash="dash", line_color="gray",
                  annotation_text=f"threshold {threshold:g}%")
    fig.update_layout(title="Authentication attempts", xaxis_title="attempt id",
                      yaxis_title="HD on stable bits (%)", yaxis_range=[0, 60],
                      margin=dict(l=50, r=20, t=50, b=40))
    return fig


def fig_inter_matrix(mat: np.ndarray, labels: list[str]) -> go.Figure:
    pct = 100 * np.asarray(mat)
    fig = go.Figure(go.Heatmap(
        z=pct, x=labels, y=labels, colorscale="Viridis", zmin=0, zmax=60,
        text=np.round(pct, 1), texttemplate="%{text}",
        colorbar=dict(title="HD %"),
        hovertemplate="%{y} vs %{x}: %{z:.2f}%<extra></extra>"))
    fig.update_layout(title="Inter-device HD matrix (majority references)",
                      height=max(350, 60 * len(labels) + 150),
                      margin=dict(l=80, r=20, t=50, b=60))
    fig.update_yaxes(autorange="reversed")
    return fig
