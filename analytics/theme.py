"""
Single source of truth for DataPulse branding.

The same palette drives the web dashboard (CSS variables), the Plotly charts
and the ReportLab PDF so that every touch-point looks like one product.
"""
from __future__ import annotations

import plotly.graph_objects as go

BRAND_NAME = "DataPulse"
TAGLINE = "Transforming Raw Data into Actionable Insights"
SUBTITLE = "Dynamic E-commerce Analytics & Recommendation Platform"

# ── Corporate palette: Dark Blue · Purple accent · White · Grey ───────────
NAVY_900 = "#070D24"
NAVY_800 = "#0B1437"
NAVY_700 = "#111B45"
NAVY_600 = "#18245A"
NAVY_500 = "#26356B"
PURPLE = "#7C3AED"
PURPLE_LIGHT = "#A78BFA"
BLUE = "#3B82F6"
CYAN = "#22D3EE"
GREEN = "#34D399"
AMBER = "#FBBF24"
ORANGE = "#F97316"
PINK = "#F472B6"
RED = "#F87171"
WHITE = "#FFFFFF"
GREY_100 = "#F3F4F6"
GREY_300 = "#D1D5DB"
GREY_500 = "#6B7280"
GREY_700 = "#374151"
TEXT_DARK = "#E8ECFF"
TEXT_MUTED = "#9AA5CE"

COLORWAY = [PURPLE, BLUE, CYAN, PURPLE_LIGHT, GREEN, AMBER, PINK, "#60A5FA", RED, "#94A3B8"]

SEGMENT_COLORS = {
    "VIP Customers": AMBER,
    "Loyal Customers": PURPLE,
    "Regular Customers": BLUE,
    "At Risk Customers": ORANGE,
    "Lost Customers": "#94A3B8",
}

REASON_COLORS = {
    "Frequently purchased together": PURPLE,
    "Popular among repeat customers": BLUE,
    "High demand product": ORANGE,
    "Trending product": GREEN,
    "Customer favourite": PINK,
}

HEATMAP_DARK = [[0, "#111B45"], [0.5, PURPLE], [1, CYAN]]
HEATMAP_LIGHT = [[0, "#EEF2FF"], [0.5, PURPLE_LIGHT], [1, "#2E1065"]]

_FONT = "Inter, 'Segoe UI', system-ui, -apple-system, Roboto, Arial, sans-serif"
_GRID_DARK = "rgba(154,165,206,0.14)"
_GRID_LIGHT = "#E5E7EB"


def style_figure(fig: go.Figure, height: int = 360, legend: bool = True,
                 margin: dict | None = None) -> go.Figure:
    """Apply the DataPulse dark theme to a Plotly figure (in place)."""
    fig.update_layout(
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=_FONT, color=TEXT_DARK, size=12),
        colorway=COLORWAY,
        margin=margin or dict(l=56, r=24, t=24, b=48),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                    bgcolor="rgba(0,0,0,0)", font=dict(size=11, color=TEXT_MUTED)),
        hoverlabel=dict(bgcolor=NAVY_700, bordercolor=PURPLE, font=dict(color=WHITE, family=_FONT)),
        hovermode="closest",
        modebar=dict(bgcolor="rgba(0,0,0,0)", color=TEXT_MUTED, activecolor=PURPLE_LIGHT),
    )
    fig.update_xaxes(gridcolor=_GRID_DARK, zerolinecolor=_GRID_DARK, linecolor=_GRID_DARK,
                     tickfont=dict(color=TEXT_MUTED), title_font=dict(color=TEXT_MUTED))
    fig.update_yaxes(gridcolor=_GRID_DARK, zerolinecolor=_GRID_DARK, linecolor=_GRID_DARK,
                     tickfont=dict(color=TEXT_MUTED), title_font=dict(color=TEXT_MUTED))
    return fig


def to_light_theme(fig: go.Figure, title: str | None = None, font_size: int | None = None) -> go.Figure:
    """Return a white-background copy of a dark-themed figure (used for PDF / PNG export)."""
    light = go.Figure(fig)
    light.update_layout(
        paper_bgcolor="white", plot_bgcolor="white",
        font=dict(color="#1F2937"),
        hoverlabel=dict(bgcolor="white", font=dict(color="#1F2937")),
        legend=dict(font=dict(color=GREY_700)),
        margin=dict(l=60, r=30, t=50 if title else 30, b=55),
    )
    if font_size:                                   # print export: bigger type so it stays legible when scaled to the page
        light.update_layout(font=dict(size=font_size), legend=dict(font=dict(size=font_size - 1)))
    if title:
        light.update_layout(title=dict(text=title, x=0.01, font=dict(size=16, color=NAVY_800)))
    light.update_xaxes(gridcolor=_GRID_LIGHT, zerolinecolor=_GRID_LIGHT, linecolor=GREY_300,
                       tickfont=dict(color=GREY_700), title_font=dict(color=GREY_700))
    light.update_yaxes(gridcolor=_GRID_LIGHT, zerolinecolor=_GRID_LIGHT, linecolor=GREY_300,
                       tickfont=dict(color=GREY_700), title_font=dict(color=GREY_700))
    if light.layout.polar:
        light.update_layout(polar=dict(
            bgcolor="white",
            radialaxis=dict(gridcolor=_GRID_LIGHT, linecolor=GREY_300, tickfont=dict(color=GREY_700)),
            angularaxis=dict(gridcolor=_GRID_LIGHT, linecolor=GREY_300, tickfont=dict(color=GREY_700)),
        ))
    # annotations (donut centre text, median line label …) were styled for a dark background
    for ann in light.layout.annotations:
        ann.update(font=dict(color=NAVY_800, size=ann.font.size or 13))
    for trace in light.data:
        if isinstance(trace, go.Heatmap):
            trace.update(colorscale=HEATMAP_LIGHT, colorbar=dict(tickfont=dict(color=GREY_700), thickness=10,
                                                                  outlinewidth=0))
        elif isinstance(trace, go.Pie):
            trace.update(marker=dict(colors=trace.marker.colors, line=dict(color="white", width=2)))
        elif isinstance(trace, go.Funnel):
            trace.update(connector=dict(line=dict(color=GREY_300)))
        elif isinstance(trace, (go.Bar, go.Histogram)):
            if trace.marker is not None and trace.marker.line is not None and trace.marker.line.color == NAVY_800:
                trace.marker.line.color = "white"
            if isinstance(trace, go.Bar) and trace.textfont is not None:
                trace.update(textfont=dict(color=GREY_700))
        elif isinstance(trace, (go.Scatter, go.Scattergl)):
            if trace.textfont is not None and trace.textfont.color == TEXT_MUTED:
                trace.update(textfont=dict(color=GREY_700, size=trace.textfont.size))
            if trace.marker is not None and trace.marker.line is not None and trace.marker.line.color == NAVY_800:
                trace.marker.line.color = "white"
    return light
