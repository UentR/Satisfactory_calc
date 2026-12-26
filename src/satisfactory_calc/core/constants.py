from __future__ import annotations

import sys
from pathlib import Path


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