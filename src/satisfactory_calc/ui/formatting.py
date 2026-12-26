from __future__ import annotations

import math


def fmt_num(val: float, max_dec: int = 4) -> str:
    """Affiche un flottant sans zéros inutiles (ex: 420.0 -> '420', 80.50 -> '80.5')."""
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def format_clock_split(machines: float) -> str:
    """
    Retourne la liste complète des machines à régler en jeu.
    - Si le reste est >= 1 % : machines à 100 % + 1 machine au pourcentage exact.
    - Si le reste est < 1 % (avec >= 1 machine pleine) : répartit (100 % + reste) à parts égales sur 2 machines.
    - Si le total est < 0,01 machine (< 1 %) : signale le plancher du jeu (1 %).
    """
    if machines <= 1e-9:
        return "0"

    full = int(math.floor(machines + 1e-9))
    rem = machines - full

    if rem >= 1.0 - 1e-6:
        full += 1
        rem = 0.0
    if rem <= 1e-6:
        return f"{full} × 100 %"

    pct = rem * 100.0

    # Cas standard : reste >= 1 %
    if pct >= 1.0 - 1e-6:
        pct_str = fmt_num(pct, 4)
        if full == 0:
            return f"1 × {pct_str} %"
        return f"{full} × 100 % + 1 × {pct_str} %"

    # Cas reste < 1 % avec au moins 1 machine pleine : répartition symétrique sur 2 machines
    if full >= 1:
        half_pct = (100.0 + pct) / 2.0
        half_str = fmt_num(half_pct, 4)
        rem_full = full - 1
        if rem_full == 0:
            return f"2 × {half_str} %"
        return f"{rem_full} × 100 % + 2 × {half_str} %"

    # Cas extrême : moins de 0,01 machine au total (impossible sous 1 % en jeu)
    return f"1 × 1 % (min jeu ; théorique {fmt_num(pct, 4)} %)"