from __future__ import annotations

import math

import numpy as np
from scipy.optimize import linprog

from satisfactory_calc.core.lp_builder import solve_quantized_milp


def _compute_net_vector(x_vec: np.ndarray, lp: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Retourne (u_total, u_full, net_total) pour un vecteur solution complet."""
    n_act = lp["n_act"]
    u_offset = lp["u_offset"]
    e_offset = lp["e_offset"]
    s_offset = lp["s_offset"]

    x = x_vec[:n_act]
    u_base = x_vec[u_offset:e_offset]
    u_extra = x_vec[e_offset:s_offset] if lp["n_extra"] > 0 else np.zeros(lp["n_in"], dtype=float)
    u_total = u_base + u_extra

    u_full = np.zeros(lp["n_items"], dtype=float)
    for k, item_id in enumerate(lp["input_list"]):
        u_full[lp["item_to_idx"][item_id]] = u_total[k]

    net_total = lp["A_net"] @ x + u_full
    return u_total, u_full, net_total


def _lexicographic_cleanup(
    x_vec: np.ndarray,
    lp: dict,
    protected_items: set[str],
    min_targets: dict[str, float],
    min_power_mw: float,
    lock_achieved_power: bool,
    decimals: int | None,
    time_limit: float,
    mip_rel_gap: float,
) -> np.ndarray:
    """
    Couche 1 : passe lexicographique dédiée à échelle O(1).
    Verrouille les sorties ciblées et la puissance atteintes, borne 0 <= x <= x* et 0 <= u <= u*,
    puis minimise sum(x) + 0.01*sum(u) + 0.1*sum(surplus_non_ciblés).
    """
    n_act = lp["n_act"]
    n_in = lp["n_in"]
    n_extra = lp["n_extra"]
    n_items = lp["n_items"]
    n_vars = lp["n_vars"]
    u_offset = lp["u_offset"]
    e_offset = lp["e_offset"]
    s_offset = lp["s_offset"]

    x_star = np.maximum(0.0, x_vec[:n_act])
    u_base_star = np.maximum(0.0, x_vec[u_offset:e_offset])
    u_extra_star = np.maximum(0.0, x_vec[e_offset:s_offset]) if n_extra > 0 else np.zeros(0, dtype=float)
    _, _, net_star = _compute_net_vector(x_vec, lp)

    # 1. Bornes resserrées : 0 <= x <= x*, 0 <= u <= u* (réduction uniquement)
    cont_act: set[int] = set(lp.get("continuous_act_indices", set()))
    clean_bounds: list[tuple[float, float | None]] = []
    for j in range(n_act):
        orig_lo, orig_hi = lp["bounds"][j]
        lo = float(orig_lo) if orig_lo is not None else 0.0
        if decimals is not None and j not in cont_act:
            hi = float(x_star[j])
        else:
            hi = 0.0 if x_star[j] <= 1e-11 else float(x_star[j]) * (1.0 + 1e-9) + 1e-9
        if orig_hi is not None:
            hi = min(hi, float(orig_hi))
        clean_bounds.append((lo, max(lo, hi)))

    for k in range(n_in):
        orig_lo, orig_hi = lp["bounds"][u_offset + k]
        lo = float(orig_lo) if orig_lo is not None else 0.0
        hi = float(u_base_star[k]) + 1e-7
        if orig_hi is not None:
            hi = min(hi, float(orig_hi))
        clean_bounds.append((lo, max(lo, hi)))

    for k in range(n_extra):
        orig_lo, orig_hi = lp["bounds"][e_offset + k]
        lo = float(orig_lo) if orig_lo is not None else 0.0
        hi = float(u_extra_star[k]) + 1e-7
        if orig_hi is not None:
            hi = min(hi, float(orig_hi))
        clean_bounds.append((lo, max(lo, hi)))

    # Verrouillage des sorties ciblées atteintes (tout en gardant s_i == 0 sur zero_surplus_items)
    for i, item_id in enumerate(lp["items_list"]):
        _, orig_hi = lp["bounds"][s_offset + i]
        req = float(min_targets.get(item_id, 0.0))
        if item_id in protected_items:
            achieved = max(0.0, float(net_star[i]))
            tol = max(1e-7, 1e-9 * achieved)
            req = max(req, max(0.0, achieved - tol))
        hi = float(orig_hi) if orig_hi is not None else None
        if hi is not None:
            req = min(req, hi)
        clean_bounds.append((req, hi))

    # 2. Contraintes : identiques à lp["A_ub"] + verrouillage de la puissance atteinte si nécessaire
    A_ub = lp["A_ub"]
    b_ub = lp["b_ub"]
    if lock_achieved_power:
        achieved_power = float(lp["power_vec"] @ x_star)
        tol_p = max(1e-7, 1e-9 * abs(achieved_power))
        req_power = max(float(min_power_mw), max(0.0, achieved_power - tol_p))
        if req_power > 1e-9:
            p_row = np.zeros((1, n_vars), dtype=float)
            p_row[0, :n_act] = -lp["power_vec"]
            A_ub = np.vstack([A_ub, p_row])
            b_ub = np.append(b_ub, -req_power)

    # 3. Objectif bien conditionné d'ordre O(1) :
    #    sum(x) + 0.01*sum(u) [+ 10*sum(e)] + 0.1*sum_{i non protégé} ((Ax)_i + u_i (+ e_i))
    c_clean = np.zeros(n_vars, dtype=float)
    c_clean[:n_act] = 1.0
    c_clean[u_offset:e_offset] = 0.01
    if n_extra > 0:
        c_clean[e_offset:s_offset] = 10.0

    non_protected_mask = np.ones(n_items, dtype=bool)
    for item_id in protected_items:
        idx = lp["item_to_idx"].get(item_id)
        if idx is not None:
            non_protected_mask[idx] = False
    for item_id, val in min_targets.items():
        if float(val) > 0.0:
            idx = lp["item_to_idx"].get(item_id)
            if idx is not None:
                non_protected_mask[idx] = False

    if np.any(non_protected_mask):
        surplus_weight = 0.1
        c_clean[:n_act] += surplus_weight * np.sum(lp["A_net"][non_protected_mask, :], axis=0)
        for k, item_id in enumerate(lp["input_list"]):
            if non_protected_mask[lp["item_to_idx"][item_id]]:
                c_clean[u_offset + k] += surplus_weight
                if n_extra > 0:
                    c_clean[e_offset + k] += surplus_weight

    lp_clean = dict(lp)
    lp_clean["A_ub"] = A_ub
    lp_clean["b_ub"] = b_ub
    lp_clean["bounds"] = clean_bounds

    if decimals is None:
        res = linprog(
            c=c_clean,
            A_ub=A_ub,
            b_ub=b_ub,
            A_eq=lp.get("A_eq"),
            b_eq=lp.get("b_eq"),
            bounds=clean_bounds,
            method="highs",
        )
        if res.success and res.x is not None:
            return res.x.copy()
        return x_vec.copy()

    res_milp = solve_quantized_milp(
        lp=lp_clean,
        c=c_clean,
        decimals=decimals,
        time_limit=time_limit,
        mip_rel_gap=mip_rel_gap,
    )
    if res_milp.success and res_milp.x is not None:
        return res_milp.x.copy()
    return x_vec.copy()


def _analytical_fixpoint_polish(
    x_vec: np.ndarray,
    lp: dict,
    activities: list[dict],
    protected_items: set[str],
    min_targets: dict[str, float],
    decimals: int | None,
    sink_raw_inputs: bool,
) -> np.ndarray:
    """
    Couche 2 : polissage analytique déterministe en point fixe (< 1 ms).
    1. Clamp exact des entrées continues non ciblées (ex. Eau -> 0 surplus garanti).
    2. Réduction exacte (ou par pas 10^-decimals) des recettes mono-produit sans énergie ni
       sous-produits (ex. Photonic Matter et leur chaîne amont), en protégeant zero_surplus_items.
    """
    out = x_vec.copy()
    n_act = lp["n_act"]
    n_in = lp["n_in"]
    n_extra = lp["n_extra"]
    u_offset = lp["u_offset"]
    e_offset = lp["e_offset"]
    s_offset = lp["s_offset"]

    A_net = lp["A_net"]
    power_vec = lp["power_vec"]
    item_to_idx = lp["item_to_idx"]
    input_list = lp["input_list"]
    input_to_idx = lp["input_to_idx"]
    zero_surplus_items: set[str] = set(lp.get("zero_surplus_items", set()))

    x = np.maximum(0.0, out[:n_act])
    u_base = np.maximum(0.0, out[u_offset:e_offset])
    u_extra = np.maximum(0.0, out[e_offset:s_offset]) if n_extra > 0 else np.zeros(n_in, dtype=float)

    # Mémorise les sorties nettes protégées avant polissage
    _, _, initial_net = _compute_net_vector(out, lp)

    # Pré-identifie les activités éligibles à la réduction mono-produit
    cont_act: set[int] = set(lp.get("continuous_act_indices", set()))
    mono_candidates: list[tuple[int, str, int, float]] = []
    for j, act in enumerate(activities):
        if j in cont_act or power_vec[j] > 1e-12:
            continue
        if power_vec[j] > 1e-12:
            continue
        prods = [(item_id, coeff) for item_id, coeff in act["net_items"].items() if coeff > 1e-12]
        if len(prods) != 1:
            continue
        prod_id, p_ij = prods[0]
        if prod_id in protected_items:
            continue
        ings = [item_id for item_id, coeff in act["net_items"].items() if coeff < -1e-12]
        if any(ing_id in zero_surplus_items for ing_id in ings):
            continue
        mono_candidates.append((j, prod_id, item_to_idx[prod_id], float(p_ij)))

    scale = (10**decimals) if decimals is not None else None

    for _ in range(200):
        changed = False

        # 2A. Clamp exact des entrées continues (u_k = max(0, req - (Ax)_k))
        ax = A_net @ x
        for k, item_id in enumerate(input_list):
            i = item_to_idx[item_id]
            cur_u = float(u_base[k] + u_extra[k])
            if cur_u <= 1e-12:
                continue

            req_i = float(min_targets.get(item_id, 0.0))
            if item_id in protected_items and (sink_raw_inputs or item_id in min_targets or initial_net[i] > 1e-7):
                req_i = max(req_i, max(0.0, float(initial_net[i])))

            needed_u = max(0.0, req_i - float(ax[i]))
            if needed_u < cur_u - 1e-9:
                new_u = 0.0 if needed_u <= 1e-11 else needed_u
                cap = lp["bounds"][u_offset + k][1]
                if n_extra > 0 and cap is not None:
                    u_base[k] = min(new_u, float(cap))
                    u_extra[k] = max(0.0, new_u - float(cap))
                else:
                    u_base[k] = new_u
                    if n_extra > 0:
                        u_extra[k] = 0.0
                changed = True

        # 2B. Réduction en cascade des recettes mono-produit sans énergie ni sous-produits
        if mono_candidates:
            ax = A_net @ x
            for j, prod_id, i, p_ij in mono_candidates:
                if x[j] <= 1e-9:
                    continue
                u_val = float(u_base[input_to_idx[prod_id]] + u_extra[input_to_idx[prod_id]]) if prod_id in input_to_idx else 0.0
                net_i = float(ax[i]) + u_val
                req_i = float(min_targets.get(prod_id, 0.0))
                surplus_i = net_i - req_i

                if surplus_i <= 1e-7:
                    continue

                raw_dx = surplus_i / p_ij
                if scale is None:
                    dx = min(float(x[j]), raw_dx)
                    if dx > 1e-9:
                        x[j] = max(0.0, float(x[j]) - dx)
                        if x[j] <= 1e-11:
                            x[j] = 0.0
                        ax += A_net[:, j] * (-dx)
                        changed = True
                else:
                    max_k = int(round(float(x[j]) * scale))
                    dk = min(max_k, int(math.floor(raw_dx * scale + 1e-9)))
                    while dk > 0 and (net_i - (dk / scale) * p_ij) < req_i - 1e-8:
                        dk -= 1
                    if dk > 0:
                        dx = dk / scale
                        x[j] = round(max(0.0, (max_k - dk) / scale), decimals)
                        ax += A_net[:, j] * (-dx)
                        changed = True

        if not changed:
            break

    # Reconstruction cohérente du vecteur complet (incluant les slacks de sortie s_i)
    out[:n_act] = x
    out[u_offset:e_offset] = u_base
    if n_extra > 0:
        out[e_offset:s_offset] = u_extra

    _, _, net_final = _compute_net_vector(out, lp)
    out[s_offset:] = np.maximum(0.0, net_final)
    return out


def cleanup_solution(
    x_vec: np.ndarray,
    lp: dict,
    activities: list[dict],
    protected_items: set[str] | None = None,
    min_targets: dict[str, float] | None = None,
    min_power_mw: float = 0.0,
    lock_achieved_power: bool = False,
    decimals: int | None = None,
    sink_raw_inputs: bool = False,
    time_limit: float = 2.0,
    mip_rel_gap: float = 1e-3,
) -> np.ndarray:
    """
    Double couche de nettoyage post-résolution :
    1. Passe lexicographique dédiée (O(1), mip_rel_gap strict) pour éliminer les surproductions
       globales, cycles et recettes sans coût (ex. Photonic Matter, Eau).
    2. Polissage analytique déterministe en point fixe pour garantir 0 surplus trivial même si
       la limite de temps du MILP est atteinte.
    """
    protected = set(protected_items or set())
    targets = dict(min_targets or {})

    x_lex = _lexicographic_cleanup(
        x_vec=x_vec,
        lp=lp,
        protected_items=protected,
        min_targets=targets,
        min_power_mw=min_power_mw,
        lock_achieved_power=lock_achieved_power,
        decimals=decimals,
        time_limit=time_limit,
        mip_rel_gap=mip_rel_gap,
    )

    return _analytical_fixpoint_polish(
        x_vec=x_lex,
        lp=lp,
        activities=activities,
        protected_items=protected,
        min_targets=targets,
        decimals=decimals,
        sink_raw_inputs=sink_raw_inputs,
    )