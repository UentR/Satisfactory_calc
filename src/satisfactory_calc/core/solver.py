from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Literal

import numpy as np
from scipy.optimize import linprog

from satisfactory_calc.core.activities import (
    build_activities,
    expand_activities_for_sloop_milp,
)
from satisfactory_calc.core.cleanup import cleanup_solution
from satisfactory_calc.core.constants import DEFAULT_UNLIMITED_INPUTS
from satisfactory_calc.core.data_loader import (
    get_fluid_items,
    get_non_sinkable_waste_items,
)
from satisfactory_calc.core.lp_builder import (
    build_lp_structure,
    extract_result,
    solve_quantized_milp,
)
from satisfactory_calc.core.types import GameData, OptimizationResult, RecipeFilter


def _compute_zero_surplus_items(
    data: GameData,
    rf: RecipeFilter,
    excluded_items: set[str] | None = None,
) -> set[str] | None:
    zero: set[str] = set()
    if rf.no_nuclear_waste:
        zero |= get_non_sinkable_waste_items(data)
    if rf.balance_fluids:
        zero |= get_fluid_items(data)
    if excluded_items:
        zero -= excluded_items
    return zero or None


def _compute_milp_zero_surplus_items(
    data: GameData,
    rf: RecipeFilter,
    cand_activities: list[dict],
    excluded_items: set[str] | None = None,
) -> set[str] | None:
    """
    En MILP quantifié, n'impose flux_net == 0 que sur les déchets nucléaires et les fluides
    issus de recettes multi-produits (sous-produits pouvant bloquer une ligne).
    """
    zero: set[str] = set()
    if rf.no_nuclear_waste:
        zero |= get_non_sinkable_waste_items(data)
    if rf.balance_fluids:
        fluid_ids = get_fluid_items(data)
        for act in cand_activities:
            prods = [i for i, v in act["net_items"].items() if v > 1e-12]
            if len(prods) >= 2:
                for p in prods:
                    if p in fluid_ids:
                        zero.add(p)
    if excluded_items:
        zero -= excluded_items
    return zero or None


def _get_fluid_packager_indices(
    cand_activities: list[dict],
    data: GameData,
    rf: RecipeFilter,
) -> set[int]:
    """Laisse les Packagers de vidange (fluide -> solide) en continu dans le MILP."""
    if not (rf.balance_fluids and rf.allow_fluid_packaging_sink):
        return set()
    fluid_ids = get_fluid_items(data)
    indices: set[int] = set()
    for j, act in enumerate(cand_activities):
        if act["kind"] != "recipe" or "packager" not in act.get("machine", "").lower():
            continue
        net = act["net_items"]
        consumes_fluid = any(i in fluid_ids and v < -1e-12 for i, v in net.items())
        produces_fluid = any(i in fluid_ids and v > 1e-12 for i, v in net.items())
        if consumes_fluid and not produces_fluid:
            indices.add(j)
    return indices


def _apply_cont_window(
    lp_cand: dict,
    cand_activities: list[dict],
    cont_rates: dict[str, float],
    sloop_candidates: set[str] | None = None,
    margin_abs: float = 5.0,
    margin_rel: float = 0.10,
) -> dict:
    lp_win = dict(lp_cand)
    bounds = list(lp_cand["bounds"])
    cont_act = lp_cand.get("continuous_act_indices", set())
    sloop_set = sloop_candidates or set()
    for j, act in enumerate(cand_activities):
        if j in cont_act:
            continue
        if int(act.get("somersloops_per_machine", 0)) > 0:
            continue
        if act.get("base_recipe_id", act["id"]) in sloop_set:
            continue
        x0 = cont_rates.get(act["id"])
        if x0 is None:
            continue
        delta = max(margin_abs, margin_rel * x0)
        orig_lo, orig_hi = bounds[j]
        lo = max(float(orig_lo) if orig_lo is not None else 0.0, x0 - delta)
        hi = x0 + delta
        if orig_hi is not None:
            hi = min(hi, float(orig_hi))
        bounds[j] = (lo, max(lo, hi))
    lp_win["bounds"] = bounds
    return lp_win


def _cap_sloop_bounds_for_cleanup(
    lp_struct: dict,
    activities: list[dict],
    x_vec: np.ndarray,
    sloop_machines: dict[str, int] | None = None,
) -> dict:
    """
    Plafonne les bornes supérieures des activités sloopées avant cleanup_solution
    pour garantir qu'aucun Somersloop supplémentaire ne puisse être consommé.
    """
    lp_capped = dict(lp_struct)
    bounds = list(lp_struct["bounds"])
    for j, act in enumerate(activities):
        if int(act.get("somersloops_per_machine", 0)) <= 0:
            continue
        lo, hi = bounds[j]
        if sloop_machines is not None:
            m_cnt = int(sloop_machines.get(act["id"], 0))
            cap = float(act.get("max_clock", 1.0)) * m_cnt
        else:
            cap = max(0.0, float(x_vec[j]))
        new_hi = min(float(hi), cap) if hi is not None else cap
        bounds[j] = (lo, max(float(lo), new_hi))
    lp_capped["bounds"] = bounds
    return lp_capped


def _select_milp_sets(
    activities: list[dict],
    cont_result: OptimizationResult,
    rf: RecipeFilter,
    lp_res=None,
    extra_top_k: int = 10,
) -> tuple[set[str], set[str]]:
    """
    Retourne (active_base_ids, sloop_candidates) à partir de la Passe 1 LP.
    Inclut les recettes sloopées en LP + les `extra_top_k` meilleures recettes actives
    au coût réduit minimal afin d'exploiter les derniers Somersloops en slots partiels.
    """
    act_by_id = {a["id"]: a for a in activities}
    active_base_ids: set[str] = set()
    sloop_candidates: set[str] = set()

    for aid in cont_result.recipe_rates:
        a = act_by_id.get(aid)
        if not a:
            continue
        base_id = a.get("base_recipe_id", aid)
        active_base_ids.add(base_id)
        if int(a.get("somersloops_per_machine", 0)) > 0:
            sloop_candidates.add(base_id)

    active_base_ids.update(cont_result.generator_rates.keys())

    if rf.max_somersloops > 0:
        marginals = getattr(getattr(lp_res, "lower", None), "marginals", None)
        if marginals is not None and len(marginals) >= len(activities):
            scored = [
                (float(marginals[j]), a.get("base_recipe_id", a["id"]))
                for j, a in enumerate(activities)
                if int(a.get("somersloops_per_machine", 0)) > 0
                and a.get("base_recipe_id", a["id"]) in active_base_ids
                and a.get("base_recipe_id", a["id"]) not in sloop_candidates
            ]
            for _, rid in sorted(scored)[:extra_top_k]:
                sloop_candidates.add(rid)
        elif not sloop_candidates:
            # Fallback si les coûts réduits ne sont pas exposés
            for a in activities:
                base_id = a.get("base_recipe_id", a["id"])
                if (
                    int(a.get("somersloops_per_machine", 0)) > 0
                    and base_id in active_base_ids
                ):
                    sloop_candidates.add(base_id)

    return active_base_ids, sloop_candidates


def _expand_activities_for_fluid_packaging(
    active_activities: list[dict],
    all_activities: list[dict],
    data: GameData,
) -> list[dict]:
    """Ajoute les recettes Package (fluide -> solide) et contenants sans écraser les variantes __SLOOP_k."""
    fluid_ids = get_fluid_items(data)
    active_ids = {a["id"] for a in active_activities}
    active_fluids = {
        item_id
        for a in active_activities
        for item_id in a["net_items"]
        if item_id in fluid_ids
    }
    if not active_fluids:
        return active_activities

    added_ids: set[str] = set()
    needed_containers: set[str] = set()
    for a in all_activities:
        if (
            a["id"] in active_ids
            or a["kind"] != "recipe"
            or int(a.get("somersloops_per_machine", 0)) > 0
        ):
            continue
        net = a["net_items"]
        consumes_active_fluid = any(i in active_fluids and v < 0 for i, v in net.items())
        produces_fluid = any(i in fluid_ids and v > 0 for i, v in net.items())
        if (
            consumes_active_fluid
            and not produces_fluid
            and "packager" in a.get("machine", "").lower()
        ):
            added_ids.add(a["id"])
            for i, v in net.items():
                if v < 0 and i not in fluid_ids:
                    needed_containers.add(i)

    if needed_containers:
        for a in all_activities:
            if (
                a["id"] in active_ids
                or a["id"] in added_ids
                or a["kind"] != "recipe"
                or int(a.get("somersloops_per_machine", 0)) > 0
            ):
                continue
            if any(i in needed_containers and v > 0 for i, v in a["net_items"].items()):
                added_ids.add(a["id"])

    if not added_ids:
        return active_activities
    return list(active_activities) + [a for a in all_activities if a["id"] in added_ids]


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
    rf = recipe_filter or RecipeFilter()
    activities = build_activities(data, rf)
    input_bounds: dict[str, float | None] = (
        {k: float(v) for k, v in input_limits.items()}
        if input_limits is not None
        else {res_id: None for res_id in data.raw_resources}
    )
    # Garantit l'Eau illimitée (minimisée) même quand input_limits est fourni
    for item_id in DEFAULT_UNLIMITED_INPUTS:
        input_bounds[item_id] = None

    protected = {k for k, v in targets.items() if float(v) > 0.0}
    zero_surplus = _compute_zero_surplus_items(data, rf, excluded_items=protected)

    use_soft = soft_input_limits and input_limits is not None
    lp = build_lp_structure(
        activities=activities,
        input_bounds=input_bounds,
        min_targets=targets,
        min_power_mw=min_power_mw,
        extra_items=set(),
        soft_inputs=use_soft,
        zero_surplus_items=zero_surplus,
        max_somersloops=rf.max_somersloops,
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
        # Micro-pénalité en Passe 1 pour ne pas gaspiller de sloops sans gain
        for j, act in enumerate(lp_struct["activities"]):
            sl_cost = float(act.get("sloop_cost_per_rate", 0.0))
            if sl_cost > 0.0:
                c_vec[j] += 1e-5 * sl_cost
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
    if not res.success or res.x is None:
        return extract_result(res, lp, activities, data, None)

    lp_clean_cont = (
        _cap_sloop_bounds_for_cleanup(lp, activities, res.x)
        if rf.max_somersloops > 0
        else lp
    )
    x_cont_clean = cleanup_solution(
        x_vec=res.x,
        lp=lp_clean_cont,
        activities=activities,
        protected_items=protected,
        min_targets=targets,
        min_power_mw=min_power_mw,
        lock_achieved_power=False,
        decimals=None,
    )
    cont_obj = float(c @ x_cont_clean)
    cont_res_obj = SimpleNamespace(success=True, message=res.message, x=x_cont_clean, fun=cont_obj)
    cont_result = extract_result(cont_res_obj, lp, activities, data, cont_obj)

    active_base_ids, sloop_candidates = _select_milp_sets(
        activities, cont_result, rf, lp_res=res
    )
    has_sloops = rf.max_somersloops > 0 and bool(sloop_candidates)
    if not cont_result.success or (machine_decimals is None and not has_sloops):
        return cont_result
    if not active_base_ids:
        return cont_result

    # --- Passe 2 : MILP (quantification machine et/ou Somersloops discrets à slots partiels) ---
    def _run_target_milp(cand_activities: list[dict]):
        milp_zero = (
            _compute_milp_zero_surplus_items(data, rf, cand_activities, protected)
            if machine_decimals is not None
            else zero_surplus
        )
        cont_idx = (
            _get_fluid_packager_indices(cand_activities, data, rf)
            if machine_decimals is not None
            else set()
        )
        lp_cand = build_lp_structure(
            activities=cand_activities,
            input_bounds=input_bounds,
            min_targets=targets,
            min_power_mw=min_power_mw,
            extra_items=set(),
            soft_inputs=use_soft,
            zero_surplus_items=milp_zero,
            continuous_act_indices=cont_idx,
            max_somersloops=rf.max_somersloops,
        )
        c_cand = _make_target_c(lp_cand)
        return lp_cand, c_cand, solve_quantized_milp(lp_cand, c_cand, decimals=machine_decimals)

    active_activities = expand_activities_for_sloop_milp(
        activities, active_base_ids, sloop_candidates, data, rf
    )
    lp_red, c_red, milp_res = _run_target_milp(active_activities)

    if (
        (not milp_res.success or milp_res.x is None)
        and rf.balance_fluids
        and rf.allow_fluid_packaging_sink
    ):
        expanded = _expand_activities_for_fluid_packaging(active_activities, activities, data)
        if len(expanded) > len(active_activities):
            active_activities = expanded
            lp_red, c_red, milp_res = _run_target_milp(active_activities)

    if not milp_res.success or milp_res.x is None:
        return extract_result(milp_res, lp_red, active_activities, data, None)

    lp_clean_milp = (
        _cap_sloop_bounds_for_cleanup(
            lp_red, active_activities, milp_res.x, getattr(milp_res, "sloop_machines", {})
        )
        if has_sloops
        else lp_red
    )
    x_milp_clean = cleanup_solution(
        x_vec=milp_res.x,
        lp=lp_clean_milp,
        activities=active_activities,
        protected_items=protected,
        min_targets=targets,
        min_power_mw=min_power_mw,
        lock_achieved_power=False,
        decimals=machine_decimals,
    )
    milp_obj = float(c_red @ x_milp_clean)
    milp_clean_obj = SimpleNamespace(
        success=True,
        message=milp_res.message,
        x=x_milp_clean,
        fun=milp_obj,
    )
    return extract_result(milp_clean_obj, lp_red, active_activities, data, milp_obj)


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
    Inclut une passe anti-dégénérescence continue puis le MILP (quantification et/ou Somersloops).
    """
    rf = recipe_filter or RecipeFilter()
    min_targets = min_targets or {}
    activities = build_activities(data, rf)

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

    protected = set(obj_weights.keys()) | {k for k, v in min_targets.items() if float(v) > 0.0}
    zero_surplus = _compute_zero_surplus_items(data, rf, excluded_items=protected)

    input_bounds: dict[str, float | None] = {k: float(v) for k, v in input_limits.items()}
    for item_id in DEFAULT_UNLIMITED_INPUTS:
        input_bounds[item_id] = None

    lp = build_lp_structure(
        activities=activities,
        input_bounds=input_bounds,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        extra_items=set(obj_weights.keys()),
        zero_surplus_items=zero_surplus,
        max_somersloops=rf.max_somersloops,
    )

    c1 = np.zeros(lp["n_vars"], dtype=float)
    for item_id, w in obj_weights.items():
        c1[lp["s_offset"] + lp["item_to_idx"][item_id]] = -w
    if power_weight > 0.0:
        c1[: lp["n_act"]] -= float(power_weight) * lp["power_vec"]

    res1 = linprog(
        c=c1,
        A_ub=lp["A_ub"],
        b_ub=lp["b_ub"],
        A_eq=lp.get("A_eq"),
        b_eq=lp.get("b_eq"),
        bounds=lp["bounds"],
        method="highs",
    )
    if not res1.success or res1.x is None:
        return extract_result(res1, lp, activities, data, None)

    z_star = float(-res1.fun)

    # Passe 2 continue anti-dégénérescence (évite aussi de gaspiller des sloops hors goulot)
    c2 = np.zeros(lp["n_vars"], dtype=float)
    c2[: lp["n_act"]] = 1.0
    for j, act in enumerate(activities):
        sl_cost = float(act.get("sloop_cost_per_rate", 0.0))
        if sl_cost > 0.0:
            c2[j] += 10.0 * sl_cost
    c2[lp["u_offset"] : lp["s_offset"]] = 1e-3

    lock_row = c1.reshape(1, -1)
    best_res2 = None
    for rel_tol in (1e-6, 1e-5):
        tol = rel_tol * max(1.0, abs(z_star))
        A_ub2 = np.vstack([lp["A_ub"], lock_row])
        b_ub2 = np.append(lp["b_ub"], -z_star + tol)
        res2 = linprog(
            c=c2,
            A_ub=A_ub2,
            b_ub=b_ub2,
            A_eq=lp.get("A_eq"),
            b_eq=lp.get("b_eq"),
            bounds=lp["bounds"],
            method="highs",
        )
        if res2.success and res2.x is not None:
            best_res2 = res2
            break

    fallback_used = best_res2 is None
    raw_cont = best_res2 if best_res2 is not None else res1

    lp_clean_cont = (
        _cap_sloop_bounds_for_cleanup(lp, activities, raw_cont.x)
        if rf.max_somersloops > 0
        else lp
    )
    x_cont_clean = cleanup_solution(
        x_vec=raw_cont.x,
        lp=lp_clean_cont,
        activities=activities,
        protected_items=protected,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        lock_achieved_power=(power_weight > 0.0),
        decimals=None,
        sink_raw_inputs=sink_raw_inputs,
    )
    cont_msg = (
        f"{raw_cont.message} (nettoyage post-fallback passe 2)"
        if fallback_used
        else raw_cont.message
    )
    real_cont_obj = float(-(c1 @ x_cont_clean))
    cont_clean_obj = SimpleNamespace(
        success=True,
        message=cont_msg,
        x=x_cont_clean,
        fun=-real_cont_obj,
    )
    cont_result = extract_result(cont_clean_obj, lp, activities, data, real_cont_obj)

    active_base_ids, sloop_candidates = _select_milp_sets(
        activities, cont_result, rf, lp_res=res1
    )
    has_sloops = rf.max_somersloops > 0 and bool(sloop_candidates)
    if not cont_result.success or (machine_decimals is None and not has_sloops):
        return cont_result
    if not active_base_ids:
        return cont_result

    # --- Passe 2 : MILP (quantification machine et/ou Somersloops discrets à slots partiels) ---
    cont_rates = {**cont_result.recipe_rates, **cont_result.generator_rates}

    def _run_max_milp(cand_activities: list[dict], use_window: bool):
        milp_zero = (
            _compute_milp_zero_surplus_items(data, rf, cand_activities, protected)
            if machine_decimals is not None
            else zero_surplus
        )
        cont_idx = (
            _get_fluid_packager_indices(cand_activities, data, rf)
            if machine_decimals is not None
            else set()
        )
        lp_cand = build_lp_structure(
            activities=cand_activities,
            input_bounds=input_bounds,
            min_targets=min_targets,
            min_power_mw=min_power_mw,
            extra_items=set(obj_weights.keys()),
            soft_inputs=False,
            zero_surplus_items=milp_zero,
            continuous_act_indices=cont_idx,
            max_somersloops=rf.max_somersloops,
        )
        c_pure_cand = np.zeros(lp_cand["n_vars"], dtype=float)
        for item_id, w in obj_weights.items():
            if item_id in lp_cand["item_to_idx"]:
                c_pure_cand[lp_cand["s_offset"] + lp_cand["item_to_idx"][item_id]] = -float(w)
        if power_weight > 0.0:
            c_pure_cand[: lp_cand["n_act"]] -= float(power_weight) * lp_cand["power_vec"]

        lp_solve = (
            _apply_cont_window(lp_cand, cand_activities, cont_rates, sloop_candidates)
            if use_window
            else lp_cand
        )
        return lp_cand, c_pure_cand, solve_quantized_milp(
            lp_solve, c_pure_cand, decimals=machine_decimals
        )

    active_activities = expand_activities_for_sloop_milp(
        activities, active_base_ids, sloop_candidates, data, rf
    )
    allow_window = machine_decimals is not None and machine_decimals >= 1 and not has_sloops
    lp_red, c_pure, milp_res = _run_max_milp(active_activities, use_window=allow_window)
    if not milp_res.success or milp_res.x is None:
        lp_red, c_pure, milp_res = _run_max_milp(active_activities, use_window=False)

    # Si infaisable OU perte > 2 % par rapport au continu, essaie en ajoutant les Packagers
    best_obj = float(-(c_pure @ milp_res.x)) if (milp_res.success and milp_res.x is not None) else -1.0
    if (
        rf.balance_fluids
        and rf.allow_fluid_packaging_sink
        and (not milp_res.success or best_obj < 0.98 * real_cont_obj)
    ):
        expanded = _expand_activities_for_fluid_packaging(active_activities, activities, data)
        if len(expanded) > len(active_activities):
            lp_exp, c_exp, res_exp = _run_max_milp(expanded, use_window=allow_window)
            if not res_exp.success or res_exp.x is None:
                lp_exp, c_exp, res_exp = _run_max_milp(expanded, use_window=False)
            if res_exp.success and res_exp.x is not None:
                exp_obj = float(-(c_exp @ res_exp.x))
                if not milp_res.success or exp_obj > best_obj:
                    active_activities, lp_red, c_pure, milp_res = expanded, lp_exp, c_exp, res_exp

    if not milp_res.success or milp_res.x is None:
        return extract_result(milp_res, lp_red, active_activities, data, None)

    lp_clean_milp = (
        _cap_sloop_bounds_for_cleanup(
            lp_red, active_activities, milp_res.x, getattr(milp_res, "sloop_machines", {})
        )
        if has_sloops
        else lp_red
    )
    x_milp_clean = cleanup_solution(
        x_vec=milp_res.x,
        lp=lp_clean_milp,
        activities=active_activities,
        protected_items=protected,
        min_targets=min_targets,
        min_power_mw=min_power_mw,
        lock_achieved_power=(power_weight > 0.0),
        decimals=machine_decimals,
        sink_raw_inputs=sink_raw_inputs,
    )
    real_obj = float(-(c_pure @ x_milp_clean))
    milp_clean_obj = SimpleNamespace(
        success=True,
        message=milp_res.message,
        x=x_milp_clean,
        fun=-real_obj,
    )
    return extract_result(milp_clean_obj, lp_red, active_activities, data, real_obj)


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
    1. Résout en continu (avec Somersloops discrets si demandés) sous `input_limits`.
    2. Arrondit chaque item actif (et la puissance si power_weight > 0) selon `round_mode`.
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