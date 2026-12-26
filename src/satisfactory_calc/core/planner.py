from __future__ import annotations

import math
from collections import defaultdict

from satisfactory_calc.core.constants import DEFAULT_UNLIMITED_INPUTS
from satisfactory_calc.core.data_loader import get_item_unit, get_machine_name
from satisfactory_calc.core.types import GameData, OptimizationResult


def compute_step_depths(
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
        active_nodes.append(
            {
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
            }
        )

    for gen_id, rate in result.generator_rates.items():
        _add_node(gen_id, rate)
    for rid, rate in result.recipe_rates.items():
        _add_node(rid, rate)

    depths, cyclic_indices = compute_step_depths(active_nodes, ignore_items=DEFAULT_UNLIMITED_INPUTS)
    for idx, node in enumerate(active_nodes):
        node["depth"] = depths[idx]
        node["in_cycle"] = idx in cyclic_indices

    steps = sorted(active_nodes, key=lambda n: (n["depth"], n["kind"] == "generator", n["name"]))

    # Reconstruction des arêtes exactes (allocation de flux par item, précision 6 décimales)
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
                edges.append(
                    {
                        "from": sources[si][0],
                        "to": sinks[ti][0],
                        "item_id": item_id,
                        "item_name": data.items.get(item_id, {}).get("name", item_id),
                        "unit": get_item_unit(data, item_id),
                        "rate": round(flow, 6),
                    }
                )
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

        items_table.append(
            {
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
            }
        )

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

    # Débits d'entrées et de sorties restants sur le graphe visible (précision 6 décimales)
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
        "visible_inputs": {k: round(v, 6) for k, v in visible_inputs.items()},
        "visible_outputs": {k: round(v, 6) for k, v in visible_outputs.items()},
        "buildings_table": buildings_table,
        "remaining_buildings_ceil": sum(b["remaining_ceil"] for b in buildings_table),
    }