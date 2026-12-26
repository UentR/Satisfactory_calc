from __future__ import annotations

import json
from pathlib import Path

from satisfactory_calc.core.constants import get_clean_data_dir
from satisfactory_calc.core.types import GameData


def load_game_data(clean_dir: Path | None = None) -> GameData:
    target_dir = clean_dir or get_clean_data_dir()

    def _read(name: str, default: dict | None = None) -> dict:
        p = target_dir / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else (default or {})

    raw_res_json = _read("raw_resources.json")
    official_raw = set(raw_res_json.get("official_resources", {}).keys())

    return GameData(
        recipes_standard=_read("recipes_standard.json"),
        recipes_alternate=_read("recipes_alternate.json"),
        recipes_packaging=_read("recipes_packaging.json"),
        items=_read("items.json"),
        fuels=_read("fuels.json"),
        generators=_read("generators.json"),
        machines=_read("machines.json"),
        raw_resources=official_raw,
    )


def get_machine_name(data: GameData, machine_id: str) -> str:
    if machine_id in data.machines:
        return data.machines[machine_id].get("name", machine_id)
    if machine_id in data.generators:
        return data.generators[machine_id].get("name", machine_id)
    return machine_id.removeprefix("Build_").removesuffix("_C").replace("Mk1", "")


def get_item_unit(data: GameData, item_id: str) -> str:
    form = data.items.get(item_id, {}).get("form", "solid")
    return "m³/min" if form in {"liquid", "gas"} else "/min"


def get_non_sinkable_waste_items(data: GameData) -> set[str]:
    """Retourne tous les items radioactifs impossibles à mettre dans l'AWESOME Sink."""
    waste = {"Desc_NuclearWaste_C", "Desc_PlutoniumWaste_C"}
    for item_id, info in data.items.items():
        if float(info.get("radioactiveDecay", 0) or 0) > 0 and float(info.get("sinkPoints", 0) or 0) <= 0:
            waste.add(item_id)
    return waste

def get_fluid_items(data: GameData) -> set[str]:
    """Retourne tous les items liquides ou gazeux (impossibles à sink directement)."""
    return {
        item_id
        for item_id, info in data.items.items()
        if info.get("form", "solid") in {"liquid", "gas"}
    }