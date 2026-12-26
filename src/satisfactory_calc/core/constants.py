from __future__ import annotations

import sys
from pathlib import Path
import math


def get_clean_data_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "data" / "clean"
    return Path("data/clean")


def get_saves_dir() -> Path:
    if getattr(sys, "frozen", False):
        saves_dir = Path.home() / ".local" / "share" / "satisfactory-calc" / "saves"
    else:
        saves_dir = Path("data/saves")
    saves_dir.mkdir(parents=True, exist_ok=True)
    return saves_dir


SAVES_DIR: Path = get_saves_dir()

MAP_RESOURCES_LIMITS: dict[str, float] = {
    "Desc_OreIron_C": 92100.0,
    "Desc_OreCopper_C": 36900.0,
    "Desc_Coal_C": 42300.0,
    "Desc_Water_C": 13125.0,
    "Desc_NitrogenGas_C": 12000.0,
    "Desc_RawQuartz_C": 13500.0,
    "Desc_Stone_C": 69300.0,
    "Desc_LiquidOil_C": 12600.0,
    "Desc_OreBauxite_C": 12300.0,
    "Desc_OreGold_C": 15000.0,
    "Desc_OreUranium_C": 2100.0,
    "Desc_SAM_C": 10200.0,
    "Desc_Sulfur_C": 10800.0,
}

DEFAULT_UNLIMITED_INPUTS: set[str] = {"Desc_Water_C"}

MAP_MAX_SOMERSLOOPS = 106
CLOCK_POWER_EXPONENT = 1.321928  # log2(2.5) en Satisfactory 1.0

# (slots_somersloop, avg_mw_100pct, peak_mw_100pct)
_MACHINE_SPECS: tuple[tuple[tuple[str, ...], int, float, float], ...] = (
    (("smelter",), 1, 4.0, 4.0),
    (("constructor",), 1, 4.0, 4.0),
    (("packager",), 0, 10.0, 10.0),
    (("assembler",), 2, 15.0, 15.0),
    (("foundry",), 2, 16.0, 16.0),
    (("refinery",), 2, 30.0, 30.0),
    (("manufacturer",), 4, 55.0, 55.0),
    (("blender",), 4, 75.0, 75.0),
    (("converter",), 2, 250.0, 400.0),
    (("hadron", "accelerator"), 4, 500.0, 750.0),
    (("quantum",), 4, 1000.0, 2000.0),
)


def get_machine_somersloop_slots(machine_id_or_name: str) -> int:
    low = machine_id_or_name.lower()
    for keys, slots, _, _ in _MACHINE_SPECS:
        if any(k in low for k in keys):
            return slots
    return 0


def get_machine_power_spec(
    machine_id_or_name: str,
    recipe_min_power: float | None = None,
    recipe_max_power: float | None = None,
) -> tuple[float, float]:
    """Retourne (avg_mw, peak_mw) à 100 % sans Somersloop."""
    if recipe_max_power and recipe_max_power > 0:
        min_p = float(recipe_min_power or 0.0)
        max_p = float(recipe_max_power)
        return ((min_p + max_p) / 2.0, max_p)

    low = machine_id_or_name.lower()
    for keys, _, avg_mw, peak_mw in _MACHINE_SPECS:
        if any(k in low for k in keys):
            return (avg_mw, peak_mw)
    return (0.0, 0.0)


def split_machine_clocks(machines: float, max_clock: float = 1.0) -> list[float]:
    """Décompose un équivalent-machine en cadences réelles par bâtiment (plafond max_clock)."""
    if machines <= 1e-9:
        return []
    full = int(math.floor(machines / max_clock + 1e-9))
    rem = machines - full * max_clock
    if rem >= max_clock - 1e-6:
        full += 1
        rem = 0.0
    if rem <= 1e-6:
        return [max_clock] * full
    if rem >= 0.01 - 1e-6:
        return [max_clock] * full + [rem]
    if full >= 1:
        half = (max_clock + rem) / 2.0
        return [max_clock] * (full - 1) + [half, half]
    return [0.01]


def estimate_step_power_mw(
    machines: float,
    avg_base_mw: float,
    peak_base_mw: float,
    max_clock: float = 1.0,
    output_mult: float = 1.0,
) -> tuple[float, float]:
    """Estime (avg_mw, peak_mw) réels d'une étape (overclock + Somersloops)."""
    if machines <= 1e-9 or (avg_base_mw <= 0 and peak_base_mw <= 0):
        return (0.0, 0.0)
    sloop_factor = output_mult**2
    clock_sum = sum(c**CLOCK_POWER_EXPONENT for c in split_machine_clocks(machines, max_clock))
    return (
        round(avg_base_mw * sloop_factor * clock_sum, 2),
        round(peak_base_mw * sloop_factor * clock_sum, 2),
    )