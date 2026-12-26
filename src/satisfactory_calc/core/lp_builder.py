from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from satisfactory_calc.core.types import GameData, OptimizationResult


def build_lp_structure(
    activities: list[dict],
    input_bounds: dict[str, float | None],
    min_targets: dict[str, float],
    min_power_mw: float,
    extra_items: set[str],
    soft_inputs: bool = False,
    zero_surplus_items: set[str] | None = None,
    continuous_act_indices: set[int] | None = None,
    max_somersloops: int = 0,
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

    zero_list = [
        item_id
        for item_id in sorted(zero_surplus_items or set())
        if item_id in item_to_idx and float(min_targets.get(item_id, 0.0)) <= 0.0
    ]
    zero_set = set(zero_list)
    ub_items = [i for i, item_id in enumerate(items_list) if item_id not in zero_set]

    sloop_costs = np.array(
        [float(act.get("sloop_cost_per_rate", 0.0)) for act in activities], dtype=float
    )
    has_lp_sloop_row = int(max_somersloops) > 0 and bool(np.any(sloop_costs > 0.0))

    n_ub_rows = (
        len(ub_items)
        + (1 if min_power_mw > 0.0 else 0)
        + (1 if has_lp_sloop_row else 0)
    )
    A_ub = np.zeros((n_ub_rows, n_vars), dtype=float)
    b_ub = np.zeros(n_ub_rows, dtype=float)

    # -(A x)_i - u_i (- e_i) + s_i <= 0 (items hors zero_surplus_items)
    for row_idx, i in enumerate(ub_items):
        item_id = items_list[i]
        A_ub[row_idx, :n_act] = -A_net[i, :]
        if item_id in input_to_idx:
            k = input_to_idx[item_id]
            A_ub[row_idx, u_offset + k] = -1.0
            if soft_inputs:
                A_ub[row_idx, e_offset + k] = -1.0
        A_ub[row_idx, s_offset + i] = 1.0

    next_row = len(ub_items)
    if min_power_mw > 0.0:
        A_ub[next_row, :n_act] = -power_vec
        b_ub[next_row] = -float(min_power_mw)
        next_row += 1

    # Contrainte continue de budget Somersloops (Passe 1 LP)
    if has_lp_sloop_row:
        A_ub[next_row, :n_act] = sloop_costs
        b_ub[next_row] = float(max_somersloops)

    # Vraies égalités (A x)_i + u_i (+ e_i) == 0 (évite la dégénérescence du simplexe)
    if zero_list:
        A_eq: np.ndarray | None = np.zeros((len(zero_list), n_vars), dtype=float)
        b_eq: np.ndarray | None = np.zeros(len(zero_list), dtype=float)
        for idx_z, item_id in enumerate(zero_list):
            i = item_to_idx[item_id]
            A_eq[idx_z, :n_act] = A_net[i, :]
            if item_id in input_to_idx:
                k = input_to_idx[item_id]
                A_eq[idx_z, u_offset + k] = 1.0
                if soft_inputs:
                    A_eq[idx_z, e_offset + k] = 1.0
    else:
        A_eq = None
        b_eq = None

    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_act
    for item_id in input_list:
        bounds.append((0.0, input_bounds[item_id]))
    if soft_inputs:
        bounds.extend([(0.0, None)] * n_in)
    for item_id in items_list:
        if item_id in zero_set:
            bounds.append((0.0, 0.0))
        else:
            bounds.append((float(min_targets.get(item_id, 0.0)), None))

    sloop_act_indices = [
        j for j, act in enumerate(activities) if int(act.get("somersloops_per_machine", 0)) > 0
    ]

    return {
        "activities": activities,
        "items_list": items_list,
        "item_to_idx": item_to_idx,
        "input_list": input_list,
        "input_to_idx": input_to_idx,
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
        "A_eq": A_eq,
        "b_eq": b_eq,
        "bounds": bounds,
        "soft_inputs": soft_inputs,
        "min_targets": dict(min_targets),
        "min_power_mw": float(min_power_mw),
        "zero_surplus_items": zero_set,
        "continuous_act_indices": set(continuous_act_indices or set()),
        "max_somersloops": int(max_somersloops),
        "sloop_act_indices": sloop_act_indices,
    }


def extract_result(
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
            somersloops_used=0,
            sloop_machines={},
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

    somersloops_used = 0
    sloop_machines: dict[str, int] = {}
    for j in range(n_act):
        act = activities[j]
        k_p = int(act.get("somersloops_per_machine", 0))
        if k_p > 0 and x[j] > 1e-7:
            c_max = float(act.get("max_clock", 1.0))
            m_cnt = int(math.ceil(float(x[j]) / c_max - 1e-6))
            if m_cnt > 0:
                sloop_machines[act["id"]] = m_cnt
                somersloops_used += m_cnt * k_p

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
        somersloops_used=somersloops_used,
        sloop_machines=sloop_machines,
    )


def _snap_scaled_int_bound(val: float, scale: float, is_upper: bool) -> float:
    """Évite qu'un artefact flottant (ex. 0.29 * 100 = 28.999999999999996) ne tronque une borne entière."""
    scaled = float(val) * scale
    nearest = round(scaled)
    if abs(scaled - nearest) <= 1e-7 * max(1.0, abs(nearest)):
        return float(nearest)
    return float(math.floor(scaled + 1e-9) if is_upper else math.ceil(scaled - 1e-9))


def solve_quantized_milp(
    lp: dict,
    c: np.ndarray,
    decimals: int | None = 2,
    time_limit: float = 30.0,
    mip_rel_gap: float = 1e-5,
) -> SimpleNamespace:
    scale = float(10**decimals) if decimals is not None else 1.0
    n_act = lp["n_act"]
    n_vars = lp["n_vars"]

    cont_act: set[int] = set(lp.get("continuous_act_indices", set()))
    if decimals is not None:
        q_mask = np.array([j not in cont_act for j in range(n_act)], dtype=bool)
        q_idx = np.flatnonzero(q_mask)
    else:
        q_mask = np.zeros(n_act, dtype=bool)
        q_idx = np.array([], dtype=int)

    col_scale = np.ones(n_vars, dtype=float)
    col_scale[q_idx] = scale

    # Normalisation de l'objectif en [-1, 1] pour éviter les dérives numériques HiGHS
    c_arr = np.asarray(c, dtype=float)
    c_scaled = c_arr / col_scale
    c_norm = float(np.max(np.abs(c_scaled))) if c_scaled.size > 0 else 0.0
    if c_norm > 0.0:
        c_scaled = c_scaled / c_norm
    else:
        c_norm = 1.0

    # Variables entières m_p >= 0 pour les machines amplifiées (slots partiels + pleins)
    max_sloops = int(lp.get("max_somersloops", 0))
    sloop_idx: list[int] = (
        [
            j
            for j in lp.get("sloop_act_indices", [])
            if int(lp["activities"][j].get("somersloops_per_machine", 0)) > 0
        ]
        if max_sloops > 0
        else []
    )
    n_sloop = len(sloop_idx)
    total_vars = n_vars + n_sloop

    c_ext = np.zeros(total_vars, dtype=float)
    c_ext[:n_vars] = c_scaled

    integrality = np.zeros(total_vars, dtype=int)
    integrality[q_idx] = 1
    if n_sloop > 0:
        integrality[n_vars:] = 1

    lb = np.zeros(total_vars, dtype=float)
    ub = np.full(total_vars, np.inf, dtype=float)
    for idx, (low, high) in enumerate(lp["bounds"]):
        if idx < n_act and q_mask[idx]:
            lb[idx] = _snap_scaled_int_bound(low, scale, is_upper=False) if low is not None else -np.inf
            ub[idx] = _snap_scaled_int_bound(high, scale, is_upper=True) if high is not None else np.inf
        else:
            lb[idx] = float(low) if low is not None else -np.inf
            ub[idx] = float(high) if high is not None else np.inf

    constraints: list[LinearConstraint] = []
    if lp.get("A_ub") is not None and len(lp["A_ub"]) > 0:
        A_ub_s = np.asarray(lp["A_ub"], dtype=float) / col_scale
        b_ub = np.asarray(lp["b_ub"], dtype=float).copy()
        row_max = np.max(np.abs(A_ub_s), axis=1)
        nz = row_max > 0.0
        A_ub_s[nz] /= row_max[nz, None]
        b_ub[nz] /= row_max[nz]
        if n_sloop > 0:
            A_ub_s = np.hstack([A_ub_s, np.zeros((A_ub_s.shape[0], n_sloop), dtype=float)])
        constraints.append(LinearConstraint(A_ub_s, -np.inf, b_ub))

    if lp.get("A_eq") is not None and len(lp["A_eq"]) > 0:
        A_eq_s = np.asarray(lp["A_eq"], dtype=float) / col_scale
        b_eq = np.asarray(lp["b_eq"], dtype=float).copy()
        row_max = np.max(np.abs(A_eq_s), axis=1)
        nz = row_max > 0.0
        A_eq_s[nz] /= row_max[nz, None]
        b_eq[nz] /= row_max[nz]
        if n_sloop > 0:
            A_eq_s = np.hstack([A_eq_s, np.zeros((A_eq_s.shape[0], n_sloop), dtype=float)])
        constraints.append(LinearConstraint(A_eq_s, b_eq, b_eq))

    if n_sloop > 0:
        # n_sloop lignes : x_j - c_max * m_p <= 0
        # + 1 ligne budget : sum_p (k_p * m_p) <= max_sloops
        A_sl = np.zeros((n_sloop + 1, total_vars), dtype=float)
        b_sl = np.zeros(n_sloop + 1, dtype=float)
        sloop_eps = 1e-8  # tie-breaker après normalisation c_scaled en [-1, 1]

        for p, j in enumerate(sloop_idx):
            act = lp["activities"][j]
            k_p = int(act["somersloops_per_machine"])
            c_max = float(act.get("max_clock", 1.0))
            ub[n_vars + p] = float(max_sloops // k_p)
            # Préfère éviter les sloops inutiles et concentrer dans moins de machines (21 < 22)
            c_ext[n_vars + p] = sloop_eps * (10.0 * k_p + 1.0)

            A_sl[p, j] = 1.0 / col_scale[j]
            A_sl[p, n_vars + p] = -c_max
            A_sl[n_sloop, n_vars + p] = float(k_p)

        b_sl[n_sloop] = float(max_sloops)
        row_max = np.max(np.abs(A_sl), axis=1)
        nz = row_max > 0.0
        A_sl[nz] /= row_max[nz, None]
        b_sl[nz] /= row_max[nz]
        constraints.append(LinearConstraint(A_sl, -np.inf, b_sl))

    res = milp(
        c=c_ext,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=constraints,
        options={"time_limit": time_limit, "mip_rel_gap": mip_rel_gap},
    )

    if res.x is None or res.status not in (0, 1):
        mode_lbl = f"pas {1 / scale:g}" if decimals is not None else "Somersloops"
        return SimpleNamespace(
            success=False,
            message=f"MILP ({mode_lbl}) infaisable : {res.message}",
            x=None,
            fun=None,
            sloop_machines={},
        )

    x_full = res.x[:n_vars].copy()
    if decimals is not None and q_idx.size > 0:
        x_full[q_idx] = np.round(np.rint(x_full[q_idx]) / scale, decimals)

    sloop_machines: dict[str, int] = {}
    if n_sloop > 0:
        m_vals = np.rint(res.x[n_vars:]).astype(int)
        for p, j in enumerate(sloop_idx):
            act = lp["activities"][j]
            c_max = float(act.get("max_clock", 1.0))
            m_cnt = int(max(0, m_vals[p]))
            if m_cnt <= 0:
                x_full[j] = 0.0
            else:
                if x_full[j] > c_max * m_cnt:
                    x_full[j] = c_max * m_cnt
                if x_full[j] > 1e-7:
                    sloop_machines[act["id"]] = m_cnt

    suffix = "" if res.status == 0 else " (meilleure solution dans le temps imparti)"
    if decimals is not None:
        sloop_tag = " + Somersloops" if n_sloop > 0 else ""
        msg = f"MILP exact (pas {1 / scale:g} machine{sloop_tag}){suffix}"
    else:
        msg = f"MILP Somersloops (machines continues){suffix}"

    return SimpleNamespace(
        success=True,
        message=msg,
        x=x_full,
        fun=float(c_arr @ x_full),
        sloop_machines=sloop_machines,
    )