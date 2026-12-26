from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from satisfactory_calc.core.activities import build_activities, make_recipe_activity
from satisfactory_calc.core.constants import SAVES_DIR, get_machine_somersloop_slots
from satisfactory_calc.core.types import GameData, OptimizationResult, RecipeFilter


def serialize_result(res: OptimizationResult | None) -> dict | None:
    if res is None:
        return None
    sloop_clocks = [
        float(a.get("max_clock", 2.5))
        for a in res.activities_used
        if int(a.get("somersloops_per_machine", 0)) > 0
    ]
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
        "somersloops_used": res.somersloops_used,
        "sloop_machines": res.sloop_machines,
        "sloop_max_clock": sloop_clocks[0] if sloop_clocks else 2.5,
    }


def deserialize_result(
    payload: dict | None,
    data: GameData,
    sloop_max_clock: float | None = None,
) -> OptimizationResult | None:
    if not payload:
        return None
    eff_clock = float(
        sloop_max_clock
        if sloop_max_clock is not None
        else payload.get("sloop_max_clock", 2.5)
    )
    # Catalogue complet en fallback pour garantir la reconstruction de n'importe quelle sauvegarde
    all_acts = build_activities(
        data,
        RecipeFilter(allow_alternates=True, allow_packaging=True, allow_converter=True),
    )

    # Reconstruire les variantes amplifiées (__SLOOP_k ou __SLOOP) présentes dans la sauvegarde
    recipe_rates = dict(payload.get("recipe_rates", {}))
    existing_ids = {a["id"] for a in all_acts}
    all_recipes = {
        **data.recipes_standard,
        **data.recipes_alternate,
        **data.recipes_packaging,
    }
    for aid in recipe_rates:
        if aid in existing_ids:
            continue
        match = re.match(r"^(.*)__SLOOP(?:_(\d+))?$", aid)
        if not match:
            continue
        base_rid = match.group(1)
        r = all_recipes.get(base_rid)
        if r is None:
            continue
        slots = get_machine_somersloop_slots(r.get("machine", ""))
        if slots <= 0:
            continue
        k = int(match.group(2)) if match.group(2) is not None else slots
        k = max(1, min(slots, k))
        all_acts.append(
            make_recipe_activity(
                base_rid,
                r,
                data,
                sloop_k=k,
                sloop_slots=slots,
                sloop_max_clock=eff_clock,
                lp_continuous_twin=(match.group(2) is None),
            )
        )
        existing_ids.add(aid)

    return OptimizationResult(
        success=bool(payload.get("success", False)),
        status=str(payload.get("status", "")),
        objective_value=payload.get("objective_value"),
        recipe_rates=recipe_rates,
        generator_rates=dict(payload.get("generator_rates", {})),
        inputs_used=dict(payload.get("inputs_used", {})),
        outputs_produced=dict(payload.get("outputs_produced", {})),
        power_produced_mw=float(payload.get("power_produced_mw", 0.0)),
        total_machines=float(payload.get("total_machines", 0.0)),
        sink_points_per_min=float(payload.get("sink_points_per_min", 0.0)),
        activities_used=all_acts,
        input_overflow=dict(payload.get("input_overflow", {})),
        somersloops_used=int(payload.get("somersloops_used", 0)),
        sloop_machines={k: int(v) for k, v in payload.get("sloop_machines", {}).items()},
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
    saved_clock = raw.get("state", {}).get("sloop_max_clock")
    raw["result_obj"] = deserialize_result(
        raw.get("result"),
        data,
        sloop_max_clock=float(saved_clock) if saved_clock is not None else None,
    )
    return raw


def delete_project(stem: str, saves_dir: Path = SAVES_DIR) -> None:
    path = saves_dir / f"{stem}.json"
    if path.exists():
        path.unlink()