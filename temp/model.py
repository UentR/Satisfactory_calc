from __future__ import annotations

import sys
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from datetime import datetime
import re

import numpy as np
from types import SimpleNamespace
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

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

@dataclass
class GameData:
    recipes_standard: dict[str, dict]
    recipes_alternate: dict[str, dict]
    recipes_packaging: dict[str, dict]
    items: dict[str, dict]
    fuels: dict[str, dict]
    generators: dict[str, dict]
    machines: dict[str, dict]
    raw_resources: set[str]


@dataclass
class RecipeFilter:
    allow_alternates: bool = False
    allowed_alternates: set[str] | None = None
    allow_packaging: bool = False
    allow_converter: bool = True
    no_nuclear_waste: bool = False
    excluded_machines: set[str] = field(default_factory=set)
    excluded_recipes: set[str] = field(default_factory=set)
    allowed_generators: set[str] | None = None

def get_non_sinkable_waste_items(data: GameData) -> set[str]:
    """Retourne tous les items radioactifs impossibles à mettre dans l'AWESOME Sink."""
    waste = {"Desc_NuclearWaste_C", "Desc_PlutoniumWaste_C"}
    for item_id, info in data.items.items():
        if float(info.get("radioactiveDecay", 0) or 0) > 0 and float(info.get("sinkPoints", 0) or 0) <= 0:
            waste.add(item_id)
    return waste

@dataclass
class OptimizationResult:
    success: bool
    status: str
    objective_value: float | None
    recipe_rates: dict[str, float]
    generator_rates: dict[str, float]
    inputs_used: dict[str, float]
    outputs_produced: dict[str, float]
    power_produced_mw: float
    total_machines: float
    sink_points_per_min: float
    activities_used: list[dict] = field(default_factory=list)
    input_overflow: dict[str, float] = field(default_factory=dict)


def load_game_data(clean_dir: Path | None = None) -> GameData:
    clean_dir = clean_dir or get_clean_data_dir()
    def _read(name: str, default: dict | None = None) -> dict:
        p = clean_dir / name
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


def build_activities(data: GameData, recipe_filter: RecipeFilter | None = None) -> list[dict]:
    rf = recipe_filter or RecipeFilter()
    selected_recipes: dict[str, dict] = dict(data.recipes_standard)

    if rf.allow_alternates:
        if rf.allowed_alternates is None:
            selected_recipes.update(data.recipes_alternate)
        else:
            for rid in rf.allowed_alternates:
                if rid in data.recipes_alternate:
                    selected_recipes[rid] = data.recipes_alternate[rid]

    if rf.allow_packaging:
        selected_recipes.update(data.recipes_packaging)

    activities: list[dict] = []

    for rid, r in selected_recipes.items():
        if rid in rf.excluded_recipes:
            continue
        machine = r.get("machine", "")
        if not rf.allow_converter and "converter" in machine.lower():
            continue
        if machine in rf.excluded_machines:
            continue

        net: dict[str, float] = {}
        for item_id, qty in r.get("products", {}).items():
            net[item_id] = net.get(item_id, 0.0) + float(qty)
        for item_id, qty in r.get("ingredients", {}).items():
            net[item_id] = net.get(item_id, 0.0) - float(qty)

        activities.append({
            "id": rid,
            "label": r.get("name", rid),
            "machine": machine,
            "machine_name": get_machine_name(data, machine),
            "kind": "recipe",
            "net_items": net,
            "power_mw": 0.0,
        })

    for gen_id, spec in data.generators.items():
        if rf.allowed_generators is not None and gen_id not in rf.allowed_generators:
            continue
        power_mw = float(spec.get("powerProductionMW", 0.0) or 0.0)
        supp_ratio = float(spec.get("supplementalToPowerRatio", 0.0) or 0.0)
        if power_mw <= 0:
            continue

        for f_entry in spec.get("fuel", []):
            fuel_id = f_entry.get("mFuelClass", "")
            fuel_info = data.fuels.get(fuel_id)
            if not fuel_info or float(fuel_info.get("energyMJ", 0.0) or 0.0) <= 0:
                continue

            fuel_per_min = (power_mw * 60.0) / float(fuel_info["energyMJ"])
            net_gen: dict[str, float] = {fuel_id: -fuel_per_min}

            supp_item = f_entry.get("mSupplementalResourceClass", "").strip()
            if supp_item and supp_ratio > 0:
                net_gen[supp_item] = net_gen.get(supp_item, 0.0) - (supp_ratio * power_mw * 0.06)

            byproduct_id = f_entry.get("mByproduct", "").strip()
            byproduct_amt_raw = str(f_entry.get("mByproductAmount", "")).strip()
            if byproduct_id and byproduct_amt_raw:
                net_gen[byproduct_id] = (
                    net_gen.get(byproduct_id, 0.0) + fuel_per_min * float(byproduct_amt_raw)
                )

            activities.append({
                "id": f"{gen_id}__{fuel_id}",
                "label": f"{spec.get('name', gen_id)} ({fuel_info.get('name', fuel_id)})",
                "machine": gen_id,
                "machine_name": spec.get("name", gen_id),
                "kind": "generator",
                "net_items": net_gen,
                "power_mw": power_mw,
            })

    return activities


def _build_lp_structure(
    activities: list[dict],
    input_bounds: dict[str, float | None],
    min_targets: dict[str, float],
    min_power_mw: float,
    extra_items: set[str],
    soft_inputs: bool = False,
    zero_surplus_items: set[str] | None = None,
) -> dict:
    all_items: set[str] = set(input_bounds.keys()) | set(min_targets.keys()) | set(extra_items)
    for act in activities:
        all_items.update(act["net_items"].keys())

    items_list = sorted(all_items)
    item_to_idx = {item: idx for idx, item in enumerate(items_list)}
    input_list = sorted(input_bounds.keys())
    input_to_idx = {item: idx for idx, item in enumerate(input_list)}

    n_act = len(activities)
    n_in = len(input_list)
    n_extra = n_in if soft_inputs else 0
    n_items = len(items_list)

    u_offset = n_act
    e_offset = n_act + n_in
    s_offset = n_act + n_in + n_extra
    n_vars = s_offset + n_items

    A_net = np.zeros((n_items, n_act), dtype=float)
    power_vec = np.zeros(n_act, dtype=float)

    for j, act in enumerate(activities):
        power_vec[j] = act.get("power_mw", 0.0)
        for item_id, coeff in act["net_items"].items():
            A_net[item_to_idx[item_id], j] = coeff

    # Items dont le surplus net doit être strictement nul (sauf si explicitement demandés en cible)
    zero_list = [
        item_id
        for item_id in sorted(zero_surplus_items or set())
        if item_id in item_to_idx and float(min_targets.get(item_id, 0.0)) <= 0.0
    ]

    zero_row_offset = n_items + (1 if min_power_mw > 0.0 else 0)
    n_rows = zero_row_offset + len(zero_list)
    A_ub = np.zeros((n_rows, n_vars), dtype=float)
    b_ub = np.zeros(n_rows, dtype=float)

    # -(A x)_i - u_i (- e_i) + s_i <= 0
    A_ub[:n_items, :n_act] = -A_net
    for item_id, k in input_to_idx.items():
        A_ub[item_to_idx[item_id], u_offset + k] = -1.0
        if soft_inputs:
            A_ub[item_to_idx[item_id], e_offset + k] = -1.0
    for i in range(n_items):
        A_ub[i, s_offset + i] = 1.0

    if min_power_mw > 0.0:
        A_ub[n_items, :n_act] = -power_vec
        b_ub[n_items] = -float(min_power_mw)

    # +(A x)_i + u_i (+ e_i) <= 0  => combiné avec >= s_i >= 0, impose un flux net == 0
    for idx_z, item_id in enumerate(zero_list):
        r = zero_row_offset + idx_z
        i = item_to_idx[item_id]
        A_ub[r, :n_act] = A_net[i, :]
        if item_id in input_to_idx:
            k = input_to_idx[item_id]
            A_ub[r, u_offset + k] = 1.0
            if soft_inputs:
                A_ub[r, e_offset + k] = 1.0
        b_ub[r] = 0.0

    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_act
    for item_id in input_list:
        bounds.append((0.0, input_bounds[item_id]))
    if soft_inputs:
        bounds.extend([(0.0, None)] * n_in)
    for item_id in items_list:
        bounds.append((float(min_targets.get(item_id, 0.0)), None))

    return {
        "items_list": items_list,
        "item_to_idx": item_to_idx,
        "input_list": input_list,
        "n_act": n_act,
        "n_in": n_in,
        "n_extra": n_extra,
        "n_items": n_items,
        "n_vars": n_vars,
        "u_offset": u_offset,
        "e_offset": e_offset,
        "s_offset": s_offset,
        "A_net": A_net,
        "power_vec": power_vec,
        "A_ub": A_ub,
        "b_ub": b_ub,
        "bounds": bounds,
    }


def _extract_result(
    res,
    lp: dict,
    activities: list[dict],
    data: GameData,
    objective_value: float | None,
) -> OptimizationResult:
    if not res.success or res.x is None:
        return OptimizationResult(
            success=False,
            status=res.message,
            objective_value=None,
            recipe_rates={},
            generator_rates={},
            inputs_used={},
            outputs_produced={},
            power_produced_mw=0.0,
            total_machines=0.0,
            sink_points_per_min=0.0,
            activities_used=activities,
            input_overflow={},
        )

    n_act = lp["n_act"]
    u_offset = lp["u_offset"]
    e_offset = lp["e_offset"]
    s_offset = lp["s_offset"]

    x = res.x[:n_act]
    u_base = res.x[u_offset:e_offset]
    u_extra = res.x[e_offset:s_offset] if lp["n_extra"] > 0 else np.zeros(lp["n_in"], dtype=float)
    u_total = u_base + u_extra

    net_from_recipes = lp["A_net"] @ x
    u_full = np.zeros(lp["n_items"], dtype=float)
    for k, item_id in enumerate(lp["input_list"]):
        u_full[lp["item_to_idx"][item_id]] = u_total[k]

    net_total = net_from_recipes + u_full

    recipe_rates = {
        activities[j]["id"]: round(float(x[j]), 6)
        for j in range(n_act)
        if activities[j]["kind"] == "recipe" and x[j] > 1e-7
    }
    generator_rates = {
        activities[j]["id"]: round(float(x[j]), 6)
        for j in range(n_act)
        if activities[j]["kind"] == "generator" and x[j] > 1e-7
    }
    inputs_used = {
        lp["input_list"][k]: round(float(u_total[k]), 6)
        for k in range(lp["n_in"])
        if u_total[k] > 1e-7
    }
    input_overflow = {
        lp["input_list"][k]: round(float(u_extra[k]), 4)
        for k in range(lp["n_in"])
        if u_extra[k] > 1e-6
    }

    outputs_produced: dict[str, float] = {}
    sink_pts = 0.0
    for i, item_id in enumerate(lp["items_list"]):
        out_val = float(net_total[i])
        if out_val > 1e-7:
            outputs_produced[item_id] = round(out_val, 6)
            info = data.items.get(item_id, {})
            if info.get("form") == "solid" and info.get("sinkPoints", 0) > 0:
                sink_pts += out_val * float(info["sinkPoints"])

    return OptimizationResult(
        success=True,
        status=res.message,
        objective_value=round(float(objective_value), 6) if objective_value is not None else None,
        recipe_rates=recipe_rates,
        generator_rates=generator_rates,
        inputs_used=inputs_used,
        outputs_produced=outputs_produced,
        power_produced_mw=round(float(lp["power_vec"] @ x), 6),
        total_machines=round(float(np.sum(x)), 6),
        sink_points_per_min=round(sink_pts, 2),
        activities_used=activities,
        input_overflow=input_overflow,
    )

def _solve_quantized_milp(
    lp: dict,
    c: np.ndarray,
    decimals: int = 2,
    time_limit: float = 30.0,
    mip_rel_gap: float = 1e-5,
) -> SimpleNamespace:
    """
    Résout le problème réduit en imposant x_j = k_j / (10**decimals) avec k_j entier >= 0.
    Les variables d'entrées/sorties restent continues et toutes les contraintes (map, flux, déchets)
    sont conservées à l'identique.
    """
    scale = float(10 ** decimals)
    n_act = lp["n_act"]
    n_vars = lp["n_vars"]

    # Changement de variable x_j = k_j / scale sur les n_act premières colonnes
    c_scaled = np.asarray(c, dtype=float).copy()
    c_scaled[:n_act] /= scale

    integrality = np.zeros(n_vars, dtype=int)
    integrality[:n_act] = 1

    lb = np.zeros(n_vars, dtype=float)
    ub = np.full(n_vars, np.inf, dtype=float)
    for idx, (low, high) in enumerate(lp["bounds"]):
        factor = scale if idx < n_act else 1.0
        lb[idx] = float(low) * factor if low is not None else -np.inf
        ub[idx] = float(high) * factor if high is not None else np.inf

    constraints: list[LinearConstraint] = []
    if lp.get("A_ub") is not None and len(lp["A_ub"]) > 0:
        A_ub_s = np.asarray(lp["A_ub"], dtype=float).copy()
        A_ub_s[:, :n_act] /= scale
        b_ub = np.asarray(lp["b_ub"], dtype=float)
        constraints.append(LinearConstraint(A_ub_s, -np.inf, b_ub))

    if lp.get("A_eq") is not None and len(lp["A_eq"]) > 0:
        A_eq_s = np.asarray(lp["A_eq"], dtype=float).copy()
        A_eq_s[:, :n_act] /= scale
        b_eq = np.asarray(lp["b_eq"], dtype=float)
        constraints.append(LinearConstraint(A_eq_s, b_eq, b_eq))

    res = milp(
        c=c_scaled,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=constraints,
        options={"time_limit": time_limit, "mip_rel_gap": mip_rel_gap},
    )

    # status 0 = optimal, status 1 = time_limit atteint avec une solution entière valide
    if res.x is None or res.status not in (0, 1):
        return SimpleNamespace(
            success=False,
            message=f"MILP (pas {1 / scale:g}) infaisable : {res.message}",
            x=None,
            fun=None,
        )

    x_full = res.x.copy()
    k_int = np.rint(x_full[:n_act])
    x_full[:n_act] = np.round(k_int / scale, decimals)

    suffix = "" if res.status == 0 else " (meilleure solution dans le temps imparti)"
    return SimpleNamespace(
        success=True,
        message=f"MILP exact (pas {1 / scale:g} machine){suffix}",
        x=x_full,
        fun=float(res.fun),
    )

def solve_target(
    data: GameData,
    targets: dict[str, float],
    input_limits: dict[str, float] | None = None,
    min_power_mw: float = 0.0,
    recipe_filter: RecipeFilter | None = None,
    minimize: Literal["resources", "machines"] = "resources",
    soft_input_limits: bool = False,
    machine_decimals: int | None = None,
) -> OptimizationResult:
    activities = build_activities(data, recipe_filter)
    input_bounds: dict[str, float | None] = (
        {k: float(v) for k, v in input_limits.items()}
        if input_limits is not None
        else {res_id: None for res_id in data.raw_resources}
    )
    zero_surplus = (
        get_non_sinkable_waste_items(data)
        if (recipe_filter and recipe_filter.no_nuclear_waste)
        else None
    )

    use_soft = soft_input_limits and input_limits is not None
    lp = _build_lp_structure(
        activities=activities,
        input_bounds=input_bounds,
        min_targets=targets,
        min_power_mw=min_power_mw,
        extra_items=set(),
        soft_inputs=use_soft,
        zero_surplus_items=zero_surplus,
    )

    def _make_target_c(lp_struct: dict) -> np.ndarray:
        c_vec = np.zeros(lp_struct["n_vars"], dtype=float)
        if use_soft:
            c_vec[lp_struct["e_offset"] : lp_struct["s_offset"]] = 1e4
        if minimize == "resources":
            c_vec[lp_struct["u_offset"] : lp_struct["e_offset"]] = 1.0
            c_vec[: lp_struct["n_act"]] = 1e-4
        else:
            c_vec[: lp_struct["n_act"]] = 1.0
            c_vec[lp_struct["u_offset"] : lp_struct["e_offset"]] = 1e-4
        return c_vec

    c = _make_target_c(lp)
    res = linprog(
        c=c,
        A_ub=lp["A_ub"],
        b_ub=lp["b_ub"],
        A_eq=lp.get("A_eq"),
        b_eq=lp.get("b_eq"),
        bounds=lp["bounds"],
        method="highs",
    )
    cont_result = _extract_result(res, lp, activities, data, float(res.fun) if res.success else None)

    if not cont_result.success or machine_decimals is None:
        return cont_result

    # --- Passe 2 : MILP facteur 10**machine_decimals sur les recettes actives ---
    active_ids = set(cont_result.recipe_rates.keys()) | set(cont_result.generator_rates.keys())
    if not active_ids:
        return cont_result

    active_activities = [a for a in activities if a["id"] in active_ids]
    lp_red = _build_lp_structure(
        activities=active_activities,
        input_bounds=input_bounds,
        min_targets=targets,
        min_power_mw=min_power_mw,
        extra_items=set(),
        soft_inputs=use_soft,
        zero_surplus_items=zero_surplus,
    )
    c_red = _make_target_c(lp_red)
    milp_res = _solve_quantized_milp(lp_red, c_red, decimals=machine_decimals)
    return _extract_result(milp_res, lp_red, active_activities, data, milp_res.fun)

def solve_maximize(
    data: GameData,
    input_limits: dict[str, float],
    weights: dict[str, float] | None = None,
    power_weight: float = 0.0,
    use_sink_points: bool = False,
    sink_candidates: set[str] | None = None,
    sink_raw_inputs: bool = False,
    min_targets: dict[str, float] | None = None,
    min_power_mw: float = 0.0,
    recipe_filter: RecipeFilter | None = None,
    machine_decimals: int | None = None,
) -> OptimizationResult:
    """
    Maximise une combinaison d'items (`weights` ou Sink Points) et/ou de puissance (`power_weight`).
    Inclut une passe 2 lexicographique anti-dégénérescence.
    """
    min_targets = min_targets or {}
    activities = build_activities(data, recipe_filter)

    obj_weights: dict[str, float] = {}
    if use_sink_points:
        for item_id, info in data.items.items():
            if info.get("form") != "solid":
                continue
            pts = float(info.get("sinkPoints", 0.0) or 0.0)
            if pts <= 0:
                continue
            if sink_candidates is not None and item_id not in sink_candidates:
                continue
            if not sink_raw_inputs and item_id in input_limits:
                continue
            obj_weights[item_id] = pts
    elif weights:
        obj_weights = {k: float(v) for k, v in weights.items() if float(v) > 0}

    if not obj_weights and power_weight <= 0.0:
        raise ValueError("Définis au moins un item à maximiser, un poids puissance > 0, ou Sink Points.")

    zero_surplus = (
        get_non_sinkable_waste_items(data)
        if (recipe_filter and recipe_filter.no_nuclear_waste)
        else None
    )

    input_bounds: dict[str, float | None] = {k: float(v) for k, v in input_limits.items()}
    for item_id in DEFAULT_UNLIMITED_INPUTS:
        input_bounds[item_id] = None
    lp = _build_lp_structure(
        activities=activities,
        input_bounds=input_bounds,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        extra_items=set(obj_weights.keys()),
        zero_surplus_items=zero_surplus
    )

    c1 = np.zeros(lp["n_vars"], dtype=float)
    for item_id, w in obj_weights.items():
        c1[lp["s_offset"] + lp["item_to_idx"][item_id]] = -w
    if power_weight > 0.0:
        c1[: lp["n_act"]] -= float(power_weight) * lp["power_vec"]

    res1 = linprog(c=c1, A_ub=lp["A_ub"], b_ub=lp["b_ub"], bounds=lp["bounds"], method="highs")
    if not res1.success or res1.x is None:
        return _extract_result(res1, lp, activities, data, None)

    z_star = float(-res1.fun)

    tol = 1e-6 * max(1.0, abs(z_star))
    lock_row = c1.reshape(1, -1)
    A_ub2 = np.vstack([lp["A_ub"], lock_row])
    b_ub2 = np.append(lp["b_ub"], -z_star + tol)

    c2 = np.zeros(lp["n_vars"], dtype=float)
    c2[: lp["n_act"]] = 1.0
    c2[lp["u_offset"] : lp["s_offset"]] = 1e-3

    res2 = linprog(c=c2, A_ub=A_ub2, b_ub=b_ub2, bounds=lp["bounds"], method="highs")
    final_res = res2 if (res2.success and res2.x is not None) else res1
    cont_result = _extract_result(final_res, lp, activities, data, z_star)
    if not cont_result.success or machine_decimals is None:
        return cont_result

    # --- Passe 2 : MILP facteur 10**machine_decimals sur les recettes actives ---
    active_ids = set(cont_result.recipe_rates.keys()) | set(cont_result.generator_rates.keys())
    if not active_ids:
        return cont_result

    active_activities = [a for a in activities if a["id"] in active_ids]
    lp_red = _build_lp_structure(
        activities=active_activities,
        input_bounds=input_bounds,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        extra_items=set(obj_weights.keys()),
        soft_inputs=False,
        zero_surplus_items=zero_surplus,
    )

    c_pure = np.zeros(lp_red["n_vars"], dtype=float)
    for item_id, w in obj_weights.items():
        if item_id in lp_red["item_to_idx"]:
            c_pure[lp_red["s_offset"] + lp_red["item_to_idx"][item_id]] = -float(w)
    if power_weight > 0.0:
        c_pure[: lp_red["n_act"]] -= float(power_weight) * lp_red["power_vec"]

    # Micro-pénalité pour éviter toute surproduction intermédiaire inutile
    c_milp = c_pure.copy()
    max_c = float(np.max(np.abs(c_pure))) if np.any(c_pure != 0.0) else 1.0
    tie_eps = max(1e-9, max_c * 1e-10)
    c_milp[: lp_red["n_act"]] += tie_eps
    c_milp[lp_red["u_offset"] : lp_red["s_offset"]] += tie_eps * 0.1

    milp_res = _solve_quantized_milp(lp_red, c_milp, decimals=machine_decimals)
    real_obj = float(-(c_pure @ milp_res.x)) if (milp_res.success and milp_res.x is not None) else None
    return _extract_result(milp_res, lp_red, active_activities, data, real_obj)



def solve_maximize_rounded(
    data: GameData,
    input_limits: dict[str, float],
    weights: dict[str, float] | None = None,
    power_weight: float = 0.0,
    round_mode: Literal["ceil", "floor"] = "ceil",
    round_power: bool = True,
    min_targets: dict[str, float] | None = None,
    min_power_mw: float = 0.0,
    recipe_filter: RecipeFilter | None = None,
    machine_decimals: int | None = None,
) -> tuple[OptimizationResult, dict[str, float], float, OptimizationResult]:
    """
    1. Résout en continu sous `input_limits`.
    2. Arrondit chaque item actif (et la puissance si power_weight > 0) selon `round_mode` (ceil par défaut).
    3. Re-résout via `solve_target` (avec dépassement minimal autorisé si `ceil`).
    """
    min_targets = min_targets or {}
    cont_res = solve_maximize(
        data=data,
        input_limits=input_limits,
        weights=weights,
        power_weight=power_weight,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        recipe_filter=recipe_filter,
        machine_decimals=None,
    )
    if not cont_res.success:
        return cont_res, {}, min_power_mw, cont_res

    def _round_val(v: float) -> float:
        if round_mode == "ceil":
            return float(math.ceil(v - 1e-9)) if v > 1e-6 else 0.0
        return float(math.floor(v + 1e-9))

    rounded_targets = dict(min_targets)
    for item_id in (weights or {}):
        val = cont_res.outputs_produced.get(item_id, 0.0)
        rv = _round_val(val)
        if rv >= 1.0:
            rounded_targets[item_id] = max(rounded_targets.get(item_id, 0.0), rv)

    target_power = float(min_power_mw)
    if power_weight > 0.0:
        p_val = cont_res.power_produced_mw
        p_rounded = _round_val(p_val) if round_power else p_val
        target_power = max(target_power, p_rounded)

    verif_res = solve_target(
        data=data,
        targets=rounded_targets,
        input_limits=input_limits,
        min_power_mw=target_power,
        recipe_filter=recipe_filter,
        minimize="machines",
        soft_input_limits=(round_mode == "ceil"),
        machine_decimals=machine_decimals,
    )
    return cont_res, rounded_targets, target_power, verif_res

def _compute_step_depths(
    nodes: list[dict],
    ignore_items: set[str],
) -> tuple[list[int], set[int]]:
    """
    Calcule la profondeur (étape) via condensation des cycles (Tarjan SCC).
    Garantit des niveaux contigus 0, 1, 2, ... même en présence de boucles.
    """
    n = len(nodes)
    if n == 0:
        return [], set()

    producers_of: dict[str, list[int]] = defaultdict(list)
    for idx, node in enumerate(nodes):
        for item_id in node["raw_out"]:
            if item_id not in ignore_items:
                producers_of[item_id].append(idx)

    adj: list[set[int]] = [set() for _ in range(n)]
    for idx, node in enumerate(nodes):
        for item_id in node["raw_in"]:
            if item_id in ignore_items:
                continue
            for p_idx in producers_of.get(item_id, []):
                if p_idx != idx:
                    adj[p_idx].add(idx)

    # Algorithme de Tarjan (composantes fortement connexes)
    index_counter = 0
    indices = [-1] * n
    lowlink = [0] * n
    on_stack = [False] * n
    stack: list[int] = []
    sccs: list[list[int]] = []

    def strongconnect(v: int) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack[v] = True

        for w in adj[v]:
            if indices[w] == -1:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif on_stack[w]:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            comp: list[int] = []
            while True:
                w = stack.pop()
                on_stack[w] = False
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for v in range(n):
        if indices[v] == -1:
            strongconnect(v)

    node_to_scc = [0] * n
    cyclic_indices: set[int] = set()
    for scc_id, comp in enumerate(sccs):
        for v in comp:
            node_to_scc[v] = scc_id
        if len(comp) > 1:
            cyclic_indices.update(comp)

    # DAG condensé entre composantes
    num_sccs = len(sccs)
    scc_preds: list[set[int]] = [set() for _ in range(num_sccs)]
    for u in range(n):
        su = node_to_scc[u]
        for v in adj[u]:
            sv = node_to_scc[v]
            if su != sv:
                scc_preds[sv].add(su)

    # Plus long chemin dans le DAG condensé (toujours contigu : 0, 1, 2, ...)
    scc_depth = [-1] * num_sccs

    def get_depth(s: int) -> int:
        if scc_depth[s] != -1:
            return scc_depth[s]
        scc_depth[s] = 0 if not scc_preds[s] else 1 + max(get_depth(p) for p in scc_preds[s])
        return scc_depth[s]

    depths = [get_depth(node_to_scc[i]) for i in range(n)]
    return depths, cyclic_indices

def build_plan(
    result: OptimizationResult,
    data: GameData,
    desired_items: set[str] | None = None,
) -> dict:
    """Construit toutes les vues pour l'UI : graphe (noeuds + arêtes), étapes, items, bâtiments."""
    if not result.success:
        return {"steps": [], "edges": [], "items_table": [], "buildings_table": [], "summary": {}}

    desired_items = desired_items or set()
    act_by_id = {a["id"]: a for a in result.activities_used}
    active_nodes: list[dict] = []

    def _add_node(act_id: str, rate: float) -> None:
        act = act_by_id.get(act_id)
        if not act:
            return
        raw_in = {k: -v * rate for k, v in act["net_items"].items() if v < 0}
        raw_out = {k: v * rate for k, v in act["net_items"].items() if v > 0}
        active_nodes.append({
            "id": act_id,
            "name": act["label"],
            "machine": act["machine"],
            "machine_name": act.get("machine_name", get_machine_name(data, act["machine"])),
            "kind": act["kind"],
            "machines": rate,
            "power_mw": round(act["power_mw"] * rate, 2),
            "raw_in": raw_in,
            "raw_out": raw_out,
            "inputs": {
                data.items.get(k, {}).get("name", k): round(v, 3) for k, v in raw_in.items()
            },
            "outputs": {
                data.items.get(k, {}).get("name", k): round(v, 3) for k, v in raw_out.items()
            },
        })

    for gen_id, rate in result.generator_rates.items():
        _add_node(gen_id, rate)
    for rid, rate in result.recipe_rates.items():
        _add_node(rid, rate)

    depths, cyclic_indices = _compute_step_depths(active_nodes, ignore_items=DEFAULT_UNLIMITED_INPUTS)
    for idx, node in enumerate(active_nodes):
        node["depth"] = depths[idx]
        node["in_cycle"] = idx in cyclic_indices

    steps = sorted(active_nodes, key=lambda n: (n["depth"], n["kind"] == "generator", n["name"]))

    # Reconstruction des arêtes exactes (allocation de flux par item)
    all_flow_items = set(result.inputs_used.keys()) | set(result.outputs_produced.keys())
    for n in steps:
        all_flow_items.update(n["raw_in"].keys())
        all_flow_items.update(n["raw_out"].keys())

    edges: list[dict] = []
    for item_id in sorted(all_flow_items):
        sources: list[list] = []
        sinks: list[list] = []

        if result.inputs_used.get(item_id, 0.0) > 1e-6:
            sources.append([f"IN::{item_id}", result.inputs_used[item_id]])
        for n in steps:
            if n["raw_out"].get(item_id, 0.0) > 1e-6:
                sources.append([f"ACT::{n['id']}", n["raw_out"][item_id]])
            if n["raw_in"].get(item_id, 0.0) > 1e-6:
                sinks.append([f"ACT::{n['id']}", n["raw_in"][item_id]])
        if result.outputs_produced.get(item_id, 0.0) > 1e-6:
            sinks.append([f"OUT::{item_id}", result.outputs_produced[item_id]])

        si = ti = 0
        while si < len(sources) and ti < len(sinks):
            flow = min(sources[si][1], sinks[ti][1])
            if flow > 1e-6:
                edges.append({
                    "from": sources[si][0],
                    "to": sinks[ti][0],
                    "item_id": item_id,
                    "item_name": data.items.get(item_id, {}).get("name", item_id),
                    "unit": get_item_unit(data, item_id),
                    "rate": round(flow, 3),
                })
            sources[si][1] -= flow
            sinks[ti][1] -= flow
            if sources[si][1] <= 1e-6:
                si += 1
            if sinks[ti][1] <= 1e-6:
                ti += 1

    # Table Items
    items_table: list[dict] = []
    for item_id in sorted(all_flow_items, key=lambda k: data.items.get(k, {}).get("name", k)):
        info = data.items.get(item_id, {})
        inp = result.inputs_used.get(item_id, 0.0)
        out = result.outputs_produced.get(item_id, 0.0)
        prod_gross = sum(n["raw_out"].get(item_id, 0.0) for n in steps)
        cons_gross = sum(n["raw_in"].get(item_id, 0.0) for n in steps)

        if out > 1e-6:
            role = "Sortie" if (not desired_items or item_id in desired_items) else "Sous-produit*"
        elif inp > 1e-6:
            role = "Entrée"
        else:
            role = "Intermédiaire"

        pts = 0.0
        if out > 1e-6 and info.get("form") == "solid":
            pts = round(out * float(info.get("sinkPoints", 0) or 0), 1)

        items_table.append({
            "id": item_id,
            "name": info.get("name", item_id),
            "form": info.get("form", "solid"),
            "unit": get_item_unit(data, item_id),
            "input": round(inp, 3),
            "produced": round(prod_gross, 3),
            "consumed": round(cons_gross, 3),
            "output": round(out, 3),
            "role": role,
            "sink_points": pts,
        })

    # Table Bâtiments (groupée par machine)
    bldg_map: dict[str, dict] = {}
    for n in steps:
        m_id = n["machine"]
        if m_id not in bldg_map:
            bldg_map[m_id] = {
                "machine": n["machine_name"],
                "kind": "Générateur" if n["kind"] == "generator" else "Production",
                "exact_count": 0.0,
                "ceil_count": 0,
                "recipes": [],
            }
        bldg_map[m_id]["exact_count"] += n["machines"]
        bldg_map[m_id]["ceil_count"] += math.ceil(n["machines"] - 1e-9)
        bldg_map[m_id]["recipes"].append(f"{n['name']} (x{n['machines']:.2f})")

    buildings_table = [
        {
            "machine": v["machine"],
            "kind": v["kind"],
            "exact_count": round(v["exact_count"], 3),
            "ceil_count": v["ceil_count"],
            "details": ", ".join(v["recipes"]),
        }
        for v in sorted(bldg_map.values(), key=lambda x: (x["kind"], -x["exact_count"]))
    ]

    return {
        "steps": steps,
        "edges": edges,
        "items_table": items_table,
        "buildings_table": buildings_table,
        "desired_items": desired_items,
        "summary": {
            "power_produced_mw": result.power_produced_mw,
            "total_machines": result.total_machines,
            "total_buildings_ceil": sum(b["ceil_count"] for b in buildings_table),
            "sink_points_per_min": result.sink_points_per_min,
        },
    }

SAVES_DIR = get_saves_dir()


def simplify_plan(
    plan: dict,
    done_steps: set[str],
    data: GameData,
    collapse: bool = True,
) -> dict:
    """
    Calcule la vue simplifiée d'un plan selon les étapes marquées comme faites.
    - Si collapse=True : coupe les entrées des étapes faites et masque par parcours
      arrière (BFS) toute la chaîne amont qui ne sert qu'à ces étapes (cycles inclus).
    - Recalcule aussi le nombre de bâtiments restants à construire.
    """
    steps = plan.get("steps", [])
    edges = plan.get("edges", [])
    desired_items: set[str] = set(plan.get("desired_items", set()))

    step_by_id = {s["id"]: s for s in steps}
    valid_done = {sid for sid in done_steps if sid in step_by_id}

    if not collapse or not valid_done:
        visible_step_ids = set(step_by_id.keys())
        visible_edges = list(edges)
        hidden_step_ids: set[str] = set()
    else:
        # 1. Couper toutes les arêtes entrantes vers une étape déjà faite
        done_node_keys = {f"ACT::{sid}" for sid in valid_done}
        active_edges = [e for e in edges if e["to"] not in done_node_keys]

        # 2. Racines actives : sorties principales + générateurs (qui produisent des MW)
        all_out_keys = {e["to"] for e in edges if e["to"].startswith("OUT::")}
        roots: set[str] = set()
        for out_key in all_out_keys:
            item_id = out_key.removeprefix("OUT::")
            if (not desired_items) or (item_id in desired_items):
                roots.add(out_key)
        for s in steps:
            if s["kind"] == "generator":
                roots.add(f"ACT::{s['id']}")

        # 3. Parcours arrière (Reverse BFS) depuis les racines : s'arrête sur les étapes faites
        incoming: dict[str, list[dict]] = defaultdict(list)
        for e in active_edges:
            incoming[e["to"]].append(e)

        reachable: set[str] = set(roots)
        queue = list(roots)
        while queue:
            curr = queue.pop()
            for e in incoming.get(curr, []):
                src = e["from"]
                if src not in reachable:
                    reachable.add(src)
                    queue.append(src)

        # 4. Conserver les sous-produits issus d'étapes qui restent visibles
        visible_edges = [
            e for e in active_edges if e["from"] in reachable and e["to"] in reachable
        ]
        for e in active_edges:
            if (
                e["from"] in reachable
                and e["to"].startswith("OUT::")
                and e["to"] not in reachable
            ):
                reachable.add(e["to"])
                visible_edges.append(e)

        visible_step_ids = {
            k.removeprefix("ACT::") for k in reachable if k.startswith("ACT::")
        }
        hidden_step_ids = set(step_by_id.keys()) - visible_step_ids

    # Débits d'entrées et de sorties restants sur le graphe visible
    visible_inputs: dict[str, float] = defaultdict(float)
    visible_outputs: dict[str, float] = defaultdict(float)
    for e in visible_edges:
        if e["from"].startswith("IN::"):
            visible_inputs[e["from"].removeprefix("IN::")] += e["rate"]
        if e["to"].startswith("OUT::"):
            visible_outputs[e["to"].removeprefix("OUT::")] += e["rate"]

    visible_steps = [s for s in steps if s["id"] in visible_step_ids]

    # Mise à jour de la table Buildings (Total vs Restant à construire)
    bldg_map: dict[str, dict] = {}
    for s in steps:
        m_id = s["machine"]
        is_remaining = (s["id"] in visible_step_ids) and (s["id"] not in valid_done)
        if m_id not in bldg_map:
            bldg_map[m_id] = {
                "machine": s["machine_name"],
                "kind": "Générateur" if s["kind"] == "generator" else "Production",
                "exact_count": 0.0,
                "ceil_count": 0,
                "remaining_exact": 0.0,
                "remaining_ceil": 0,
                "recipes": [],
            }
        bldg_map[m_id]["exact_count"] += s["machines"]
        bldg_map[m_id]["ceil_count"] += math.ceil(s["machines"] - 1e-9)
        if is_remaining:
            bldg_map[m_id]["remaining_exact"] += s["machines"]
            bldg_map[m_id]["remaining_ceil"] += math.ceil(s["machines"] - 1e-9)
        prefix = "✓ " if s["id"] in valid_done else ("↳ " if s["id"] in hidden_step_ids else "")
        bldg_map[m_id]["recipes"].append(f"{prefix}{s['name']} (x{s['machines']:.2f})")

    buildings_table = [
        {
            "machine": v["machine"],
            "kind": v["kind"],
            "remaining_exact": round(v["remaining_exact"], 3),
            "remaining_ceil": v["remaining_ceil"],
            "exact_count": round(v["exact_count"], 3),
            "ceil_count": v["ceil_count"],
            "details": ", ".join(v["recipes"]),
        }
        for v in sorted(bldg_map.values(), key=lambda x: (x["kind"], -x["remaining_exact"], -x["exact_count"]))
    ]

    return {
        "visible_steps": visible_steps,
        "hidden_step_ids": hidden_step_ids,
        "valid_done": valid_done,
        "visible_edges": visible_edges,
        "visible_inputs": {k: round(v, 3) for k, v in visible_inputs.items()},
        "visible_outputs": {k: round(v, 3) for k, v in visible_outputs.items()},
        "buildings_table": buildings_table,
        "remaining_buildings_ceil": sum(b["remaining_ceil"] for b in buildings_table),
    }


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