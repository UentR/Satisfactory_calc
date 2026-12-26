from __future__ import annotations

import hashlib
from typing import Callable

_PALETTE_FALLBACK = [
    "#38bdf8",
    "#fb923c",
    "#a78bfa",
    "#34d399",
    "#f472b6",
    "#facc15",
    "#60a5fa",
    "#f87171",
    "#2dd4bf",
    "#c084fc",
    "#a3e635",
    "#fbbf24",
]


def default_fmt_num(val: float, max_dec: int = 2) -> str:
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def fmt_rate(val: float, fmt: Callable[[float, int], str]) -> str:
    if 0.0 < val < 0.0001:
        return "<0.0001"
    return fmt(val, 4 if val < 1.0 else 2)


def item_color(item_name: str) -> str:
    low = item_name.lower()
    if "water" in low:
        return "#38bdf8"
    if "heavy oil" in low or "polymer" in low:
        return "#c084fc"
    if "crude oil" in low:
        return "#a855f7"
    if "fuel" in low or "turbofuel" in low or "rocket" in low:
        return "#fb923c"
    if "rubber" in low or "plastic" in low:
        return "#3b82f6"
    if "copper" in low or "wire" in low or "cable" in low:
        return "#d97757"
    if "caterium" in low or "quickwire" in low:
        return "#facc15"
    if "aluminum" in low or "alumina" in low or "bauxite" in low or "silica" in low or "quartz" in low:
        return "#60a5fa"
    if "uranium" in low or "plutonium" in low or "ficsonium" in low or "nuclear" in low:
        return "#4ade80"
    if "nitrogen" in low or "nitric" in low:
        return "#e2e8f0"
    if "sulfur" in low or "sulfuric" in low:
        return "#fde047"
    if "coal" in low or "steel" in low:
        return "#94a3b8"
    if "iron" in low or "screw" in low or "rod" in low or "plate" in low:
        return "#cbd5e1"
    if "concrete" in low or "limestone" in low:
        return "#d6d3d1"
    digest = int(hashlib.md5(low.encode("utf-8")).hexdigest()[:8], 16)
    return _PALETTE_FALLBACK[digest % len(_PALETTE_FALLBACK)]


def wrap_text(text: str, max_chars: int, max_lines: int = 2) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if len(lines) < max_lines:
        lines.append(cur)
    else:
        lines[-1] = lines[-1][: max(1, max_chars - 1)].rstrip() + "…"

    out: list[str] = []
    for ln in lines[:max_lines]:
        if len(ln) > max_chars:
            out.append(ln[: max(1, max_chars - 1)].rstrip() + "…")
        else:
            out.append(ln)
    return out


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)].rstrip() + "…"


def est_pill_width(item_label: str, rate_label: str) -> float:
    return (len(item_label) + len(rate_label) + 2) * 6.0 + 18.0