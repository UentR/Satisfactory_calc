from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from satisfactory_calc.core.activities import build_activities
from satisfactory_calc.core.constants import SAVES_DIR
from satisfactory_calc.core.types import GameData, OptimizationResult, RecipeFilter


def serialize_result(res: OptimizationResult | None) -> dict | None:
    if res is None:
        return None
    return {
        "success": res.success,
        "status": res.status,
        "objective_value": res.objective_value,
        "recipe_rates": res.recipe_rates,
        "generator_rates": res.generator_rates,
        "inputs_used": res.inputs_used,
        "outputs_produced": res.outputs_produced,
        "power_produced_mw": res.power_produced_mw,
        "total_machines": res.total_machines,
        "sink_points_per_min": res.sink_points_per_min,
        "input_overflow": res.input_overflow,
    }


def deserialize_result(payload: dict | None, data: GameData) -> OptimizationResult | None:
    if not payload:
        return None
    # Catalogue complet en fallback pour garantir la reconstruction de n'importe quelle sauvegarde
    all_acts = build_activities(
        data,
        RecipeFilter(allow_alternates=True, allow_packaging=True, allow_converter=True),
    )
    return OptimizationResult(
        success=bool(payload.get("success", False)),
        status=str(payload.get("status", "")),
        objective_value=payload.get("objective_value"),
        recipe_rates=dict(payload.get("recipe_rates", {})),
        generator_rates=dict(payload.get("generator_rates", {})),
        inputs_used=dict(payload.get("inputs_used", {})),
        outputs_produced=dict(payload.get("outputs_produced", {})),
        power_produced_mw=float(payload.get("power_produced_mw", 0.0)),
        total_machines=float(payload.get("total_machines", 0.0)),
        sink_points_per_min=float(payload.get("sink_points_per_min", 0.0)),
        activities_used=all_acts,
        input_overflow=dict(payload.get("input_overflow", {})),
    )


def _slugify_save_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_")
    return slug or "sauvegarde"


def list_saves(saves_dir: Path = SAVES_DIR) -> dict[str, str]:
    """Retourne {filename_stem: label_affiché} triés du plus récent au plus ancien."""
    if not saves_dir.exists():
        return {}
    entries: list[tuple[str, str, str]] = []
    for p in saves_dir.glob("*.json"):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            name = raw.get("name", p.stem)
            saved_at = raw.get("saved_at", "")
            label = f"{name} ({saved_at})" if saved_at else name
            entries.append((saved_at, p.stem, label))
        except Exception:
            continue
    entries.sort(reverse=True)
    return {stem: label for _, stem, label in entries}


def save_project(
    name: str,
    ui_state: dict,
    result: OptimizationResult | None,
    desired_items: set[str],
    info_note: str,
    saves_dir: Path = SAVES_DIR,
) -> str:
    saves_dir.mkdir(parents=True, exist_ok=True)
    stem = _slugify_save_name(name)
    payload = {
        "name": name.strip() or stem,
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "state": ui_state,
        "desired_items": sorted(desired_items),
        "info_note": info_note,
        "result": serialize_result(result),
    }
    (saves_dir / f"{stem}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return stem


def load_project(stem: str, data: GameData, saves_dir: Path = SAVES_DIR) -> dict:
    path = saves_dir / f"{stem}.json"
    if not path.exists():
        raise FileNotFoundError(f"Sauvegarde introuvable : {stem}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["result_obj"] = deserialize_result(raw.get("result"), data)
    return raw


def delete_project(stem: str, saves_dir: Path = SAVES_DIR) -> None:
    path = saves_dir / f"{stem}.json"
    if path.exists():
        path.unlink()