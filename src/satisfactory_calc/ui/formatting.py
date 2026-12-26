from __future__ import annotations

from satisfactory_calc.core import split_machine_clocks


def fmt_num(val: float, max_dec: int = 4) -> str:
    """Affiche un flottant sans zéros inutiles (ex: 420.0 -> '420', 80.50 -> '80.5')."""
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def format_clock_split(machines: float, max_clock: float = 1.0) -> str:
    """
    Retourne la liste complète des machines à régler en jeu (plafond max_clock : 1.0 ou 2.5).
    - Si le reste est >= 1 % : machines à max_clock + 1 machine au pourcentage exact.
    - Si le reste est < 1 % (avec >= 1 machine pleine) : répartit (max_clock + reste) à parts égales sur 2 machines.
    - Si le total est < 0,01 machine (< 1 %) : signale le plancher du jeu (1 %).
    """
    if machines <= 1e-9:
        return "0"
    if machines < 0.01 - 1e-6:
        return f"1 × 1 % (min jeu ; théorique {fmt_num(machines * 100.0, 4)} %)"

    clocks = split_machine_clocks(machines, max_clock=max_clock)
    grouped: dict[str, int] = {}
    for c in clocks:
        pct_lbl = f"{fmt_num(c * 100.0, 4)} %"
        grouped[pct_lbl] = grouped.get(pct_lbl, 0) + 1
    return " + ".join(f"{cnt} × {pct_lbl}" for pct_lbl, cnt in grouped.items())