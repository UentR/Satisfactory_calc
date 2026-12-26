from __future__ import annotations

from typing import Callable

from satisfactory_calc.core import GameData, get_item_unit
from satisfactory_calc.graph.models import (
    NODE_GAP_Y,
    NODE_MIN_H,
    PORT_PITCH,
    Edge,
    GraphLayout,
    Node,
)
from satisfactory_calc.graph.styling import fmt_rate, item_color, truncate, wrap_text


def _is_minor_surplus(
    item_id: str,
    qty: float,
    desired: set[str],
    total_sink_pts: float,
    sink_surplus_threshold: float,
    data: GameData,
) -> bool:
    if sink_surplus_threshold <= 0.0:
        return False
    if item_id in desired:
        return False
    info = data.items.get(item_id, {})
    # Un fluide (liquide/gaz) ou un item non broyable ne peut jamais entrer dans l'AWESOME Sink
    if info.get("form", "solid") != "solid":
        return False
    if float(info.get("sinkPoints", 0.0) or 0.0) <= 0.0:
        return False
    if qty > sink_surplus_threshold + 1e-9:
        return False
    # En mode Sink Points (desired vide), ne masque jamais un produit final qui pèse >= 1 % du score
    if not desired and total_sink_pts > 0.0:
        item_pts = float(info.get("sinkPoints", 0.0) or 0.0) * qty
        if item_pts >= 0.01 * total_sink_pts:
            return False
    return True


def _compute_node_height(n: Node) -> float:
    text_h = 20.0
    if n.tag_text:
        text_h += 14.0
    text_h += len(n.title_lines) * 16.0
    text_h += len(n.sub_lines) * 14.5
    if n.extra_text:
        text_h += 16.0
    max_ports = max(len(n.in_edges), len(n.out_edges), 1)
    ports_h = max_ports * PORT_PITCH + 20.0
    return max(NODE_MIN_H, text_h, ports_h)


def _reduce_crossings(cols: list[list[Node]]) -> None:
    """Réduit les croisements entre colonnes par heuristique barycentrique."""
    num_cols = len(cols)
    for c in range(num_cols):
        cols[c].sort(key=lambda n: (n.sort_group, n.sort_name))

    rank: dict[int, float] = {}

    def _refresh_ranks() -> None:
        for col_nodes in cols:
            for r_i, nd in enumerate(col_nodes):
                rank[nd.node_idx] = float(r_i)

    _refresh_ranks()
    for _ in range(4):
        for c in range(1, num_cols):
            def _bary_left(nd: Node) -> tuple[int, float, float]:
                preds = [rank[e.src.node_idx] for e in nd.in_edges if not e.is_sink and e.src.col < c]
                b = sum(preds) / len(preds) if preds else rank[nd.node_idx]
                grp = nd.sort_group if nd.kind in {"output", "byproduct"} else 0
                return (grp, b, rank[nd.node_idx])

            cols[c].sort(key=_bary_left)
            _refresh_ranks()

        for c in range(num_cols - 2, -1, -1):
            def _bary_right(nd: Node) -> tuple[int, float, float]:
                succs = [rank[e.dst.node_idx] for e in nd.out_edges if not e.is_sink and e.dst.col > c]
                b = sum(succs) / len(succs) if succs else rank[nd.node_idx]
                grp = nd.sort_group if nd.kind in {"output", "byproduct"} else 0
                return (grp, b, rank[nd.node_idx])

            cols[c].sort(key=_bary_right)
            _refresh_ranks()


def _assign_main_ports(cols: list[list[Node]]) -> None:
    """Assigne les ports Y des nœuds principaux (sorties vers Sink regroupées en bas du bord droit)."""
    for col_nodes in cols:
        for n in col_nodes:
            n.out_edges.sort(key=lambda e: (1 if e.is_sink else 0, e.dst.cy, e.dst.col, e.edge_idx))
            n.in_edges.sort(key=lambda e: (e.src.cy, -e.src.col, e.edge_idx))

            no = len(n.out_edges)
            for idx, e in enumerate(n.out_edges):
                e.y_src = n.cy + (idx - (no - 1) / 2.0) * PORT_PITCH

            ni = len(n.in_edges)
            for idx, e in enumerate(n.in_edges):
                e.y_dst = n.cy + (idx - (ni - 1) / 2.0) * PORT_PITCH


def build_layout(
    plan: dict,
    view: dict,
    data: GameData,
    fmt: Callable[[float, int], str],
    sink_surplus_threshold: float = 1.0,
) -> GraphLayout:
    """
    Construit les colonnes actives, les nœuds, les arêtes, l'ordre barycentrique,
    les hauteurs, le placement vertical Y, les ports et l'anti-collision de moignons.
    """
    done_set: set[str] = view["valid_done"]
    desired: set[str] = set(plan.get("desired_items", set()))
    total_sink_pts = float(plan.get("summary", {}).get("sink_points_per_min", 0.0) or 0.0)

    regular_outputs: dict[str, float] = {}
    sink_outputs: dict[str, float] = {}
    for item_id, qty in view["visible_outputs"].items():
        q = float(qty)
        if _is_minor_surplus(item_id, q, desired, total_sink_pts, sink_surplus_threshold, data):
            sink_outputs[item_id] = q
        else:
            regular_outputs[item_id] = q

    # 1. Colonnes actives
    has_inputs = bool(view["visible_inputs"])
    step_depths = sorted({int(s["depth"]) for s in view["visible_steps"]})
    has_regular_outputs = bool(regular_outputs)
    has_sink = bool(sink_outputs)

    # (id_key, label, accent_color, draw_band)
    col_specs: list[tuple[str, str, str, bool]] = []
    col_key_to_idx: dict[str, int] = {}

    if has_inputs:
        col_key_to_idx["IN"] = len(col_specs)
        col_specs.append(("IN", "ENTRÉES", "#ef4444", True))
    for d in step_depths:
        ck = f"D_{d}"
        col_key_to_idx[ck] = len(col_specs)
        col_specs.append((ck, f"ÉTAPE {d + 1}", "#fa9549", True))
    if has_regular_outputs:
        col_key_to_idx["OUT"] = len(col_specs)
        col_specs.append(("OUT", "SORTIES", "#f59e0b", True))
    elif has_sink:
        # Colonne fantôme uniquement pour aligner le bloc Sink à droite des étapes
        col_key_to_idx["SINK_COL"] = len(col_specs)
        col_specs.append(("SINK_COL", "", "#64748b", False))

    if not col_specs:
        return GraphLayout(
            col_specs=[],
            cols=[],
            edges=[],
            sink_node=None,
            step_idx_to_id={},
        )

    num_cols = len(col_specs)
    cols: list[list[Node]] = [[] for _ in range(num_cols)]
    node_by_key: dict[str, Node] = {}
    step_idx_to_id: dict[int, str] = {}
    node_counter = 0
    step_counter = 0
    misc_counter = 0

    # 2A. Entrées
    for item_id, qty in sorted(
        view["visible_inputs"].items(),
        key=lambda kv: data.items.get(kv[0], {}).get("name", kv[0]).lower(),
    ):
        misc_counter += 1
        node_counter += 1
        name = data.items.get(item_id, {}).get("name", item_id)
        unit = get_item_unit(data, item_id)
        n = Node(
            key=f"IN::{item_id}",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=col_key_to_idx["IN"],
            kind="input",
            clickable=False,
            fill="#222428",
            stroke="#e53935",
            tag_text="ENTRÉE",
            tag_color="#f87171",
            title_lines=wrap_text(name, 22, 2),
            sub_lines=[f"{fmt_rate(float(qty), fmt)} {unit}"],
            sort_group=0,
            sort_name=name.lower(),
        )
        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2B. Étapes visibles (cliquables)
    for step in view["visible_steps"]:
        step_counter += 1
        node_counter += 1
        step_id = step["id"]
        step_idx_to_id[step_counter] = step_id
        m_name = step["machine_name"]
        r_name = step["name"]
        col_idx = col_key_to_idx[f"D_{int(step['depth'])}"]
        cycle_badge = " ⟳" if step.get("in_cycle") else ""

        if step_id in done_set:
            if step["kind"] == "generator":
                title_lines = [f"✓ Fait : +{step['power_mw']:.1f} MW"]
                sub_lines = wrap_text(m_name, 24, 1)
            else:
                title_lines = ["✓ Fait"]
                sub_lines = []
                for item_id, qty in list(step["raw_out"].items())[:2]:
                    iname = data.items.get(item_id, {}).get("name", item_id)
                    u = get_item_unit(data, item_id)
                    sub_lines.append(truncate(f"{fmt_rate(float(qty), fmt)} {u} {iname}", 25))
                if not sub_lines:
                    sub_lines = wrap_text(r_name, 24, 1)
            n = Node(
                key=f"ACT::{step_id}",
                node_idx=node_counter,
                dom_id=f"STEP_{step_counter}",
                col=col_idx,
                kind="step",
                clickable=True,
                fill="#162b1d",
                stroke="#66bb6a",
                title_lines=title_lines,
                sub_lines=sub_lines,
                extra_text="(clic pour déplier)",
                extra_color="#86efac",
                sort_group=0,
                sort_name=r_name.lower(),
            )
        elif step["kind"] == "generator":
            n = Node(
                key=f"ACT::{step_id}",
                node_idx=node_counter,
                dom_id=f"STEP_{step_counter}",
                col=col_idx,
                kind="step",
                clickable=True,
                fill="#1b2922",
                stroke="#43a047",
                title_lines=wrap_text(f"x{fmt(step['machines'], 4)} {m_name}", 23, 2),
                sub_lines=wrap_text(f"({r_name}){cycle_badge}", 25, 2),
                extra_text=f"+{step['power_mw']:.1f} MW",
                extra_color="#4ade80",
                sort_group=1,
                sort_name=r_name.lower(),
            )
        else:
            sloops_here = int(step.get("somersloops_used", 0))
            if sloops_here > 0:
                sloop_k = int(step.get("somersloops_per_machine", 0))
                sloop_slots = int(step.get("somersloop_slots", 0))
                out_mult = float(step.get("output_mult", 1.0))
                max_clock = float(step.get("max_clock", 1.0))
                phys_m = int(step.get("physical_machines", 0))
                est_mw = float(step.get("est_power_mw", 0.0))

                title_txt = (
                    f"{phys_m}× {m_name} (eq. {fmt(step['machines'], 2)})"
                    if max_clock > 1.0 + 1e-6
                    else f"x{fmt(step['machines'], 4)} {m_name}"
                )
                sloop_lbl = "Sloop" if sloops_here == 1 else "Sloops"
                n = Node(
                    key=f"ACT::{step_id}",
                    node_idx=node_counter,
                    dom_id=f"STEP_{step_counter}",
                    col=col_idx,
                    kind="step",
                    clickable=True,
                    fill="#2b1c34",
                    stroke="#d946ef",
                    tag_text=f"AMPLIFIÉ ×{fmt(out_mult, 2)}",
                    tag_color="#f0abfc",
                    title_lines=wrap_text(title_txt, 23, 2),
                    sub_lines=wrap_text(f"({r_name}){cycle_badge}", 25, 2),
                    extra_text=f"{sloops_here} {sloop_lbl} ({sloop_k}/{sloop_slots}) • ~{est_mw:.0f} MW",
                    extra_color="#e879f9",
                    sort_group=0,
                    sort_name=r_name.lower(),
                )
            else:
                low = m_name.lower()
                if "smelter" in low or "foundry" in low:
                    fill, stroke = "#26251c", "#eab308"
                elif "refinery" in low or "blender" in low or "packager" in low:
                    fill, stroke = "#241e29", "#ab47bc"
                else:
                    fill, stroke = "#24211e", "#fb8c00"
                n = Node(
                    key=f"ACT::{step_id}",
                    node_idx=node_counter,
                    dom_id=f"STEP_{step_counter}",
                    col=col_idx,
                    kind="step",
                    clickable=True,
                    fill=fill,
                    stroke=stroke,
                    title_lines=wrap_text(f"x{fmt(step['machines'], 4)} {m_name}", 23, 2),
                    sub_lines=wrap_text(f"({r_name}){cycle_badge}", 25, 2),
                    sort_group=0,
                    sort_name=r_name.lower(),
                )

        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2C. Sorties principales & sous-produits significatifs
    for item_id, qty in sorted(
        regular_outputs.items(),
        key=lambda kv: (
            0 if ((not desired) or (kv[0] in desired)) else 1,
            data.items.get(kv[0], {}).get("name", kv[0]).lower(),
        ),
    ):
        misc_counter += 1
        node_counter += 1
        name = data.items.get(item_id, {}).get("name", item_id)
        unit = get_item_unit(data, item_id)
        is_main = (not desired) or (item_id in desired)
        suffix = "" if is_main else "*"
        n = Node(
            key=f"OUT::{item_id}",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=col_key_to_idx["OUT"],
            kind="output" if is_main else "byproduct",
            clickable=False,
            fill="#2b231b" if is_main else "#251f29",
            stroke="#ff9800" if is_main else "#ce93d8",
            stroke_dash="" if is_main else "5 4",
            tag_text="SORTIE" if is_main else "SOUS-PRODUIT",
            tag_color="#fbbf24" if is_main else "#d8b4fe",
            title_lines=[f"{fmt_rate(qty, fmt)} {unit}"],
            sub_lines=wrap_text(f"{name}{suffix}", 24, 2),
            sort_group=0 if is_main else 1,
            sort_name=name.lower(),
        )
        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2D. Bloc AWESOME Sink unique en bas du graphe (hors des colonnes principales)
    sink_node: Node | None = None
    if has_sink:
        misc_counter += 1
        node_counter += 1
        sink_col = col_key_to_idx["OUT"] if has_regular_outputs else col_key_to_idx["SINK_COL"]
        n_items = len(sink_outputs)
        sink_node = Node(
            key="SINK::SURPLUS",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=sink_col,
            kind="sink",
            clickable=False,
            fill="#1b1e24",
            stroke="#64748b",
            stroke_dash="6 4",
            tag_text="TROP-PLEIN",
            tag_color="#94a3b8",
            title_lines=["AWESOME Sink"],
            sub_lines=[f"{n_items} surplus négligeable{'s' if n_items > 1 else ''}"],
            extra_text=f"(≤ {fmt(sink_surplus_threshold, 2)} /min)",
            extra_color="#64748b",
        )

    # 3. Créer les arêtes visibles (les petits surplus pointent directement vers sink_node)
    edges: list[Edge] = []
    for idx, e in enumerate(view["visible_edges"], start=1):
        src = node_by_key.get(e["from"])
        to_key = e["to"]
        is_sink_edge = False
        if (
            to_key.startswith("OUT::")
            and to_key.removeprefix("OUT::") in sink_outputs
            and sink_node is not None
        ):
            dst = sink_node
            is_sink_edge = True
        else:
            dst = node_by_key.get(to_key)

        if not src or not dst:
            continue

        item_name = e["item_name"]
        rate_val = float(e["rate"])
        unit_str = str(e.get("unit", "/min"))
        rate_str = f"{fmt_rate(rate_val, fmt)} {unit_str}"
        edge = Edge(
            edge_idx=idx,
            src=src,
            dst=dst,
            item_name=item_name,
            rate_str=rate_str,
            color=item_color(item_name),
            is_long=(not is_sink_edge) and ((dst.col - src.col) > 1),
            is_backward=(not is_sink_edge) and (dst.col <= src.col),
            is_sink=is_sink_edge,
        )
        edges.append(edge)
        src.out_edges.append(edge)
        dst.in_edges.append(edge)

    if sink_node is not None and not sink_node.in_edges:
        sink_node = None

    # 4. Réduction des croisements par heuristique barycentrique
    _reduce_crossings(cols)

    # 5. Hauteur de chaque carte (principales + Sink)
    for col_nodes in cols:
        for n in col_nodes:
            n.h = _compute_node_height(n)
    if sink_node is not None:
        sink_node.h = _compute_node_height(sink_node)

    # 6. Placement vertical Y des cartes principales
    for c in range(num_cols):
        y_cursor = 0.0
        for n in cols[c]:
            if c > 0:
                pred_ys = [e.src.cy for e in n.in_edges if not e.is_sink and e.src.col < c]
                if pred_ys:
                    desired_y = (sum(pred_ys) / len(pred_ys)) - n.h / 2.0
                    y_cursor = max(y_cursor, desired_y)
            n.y = y_cursor
            y_cursor = n.y + n.h + NODE_GAP_Y

    if num_cols > 1 and cols[0]:
        y_cursor = 0.0
        for n in cols[0]:
            succ_ys = [e.dst.cy for e in n.out_edges if not e.is_sink and e.dst.col > 0]
            if succ_ys:
                desired_y = (sum(succ_ys) / len(succ_ys)) - n.h / 2.0
                y_cursor = max(y_cursor, desired_y)
            n.y = y_cursor
            y_cursor = n.y + n.h + NODE_GAP_Y

    # 7. Ports Y des nœuds principaux + anti-collision de moignons horizontaux
    _assign_main_ports(cols)

    for c in range(1, num_cols):
        left_out_ports = [
            (e.y_src, e.edge_idx) for nd in cols[c - 1] for e in nd.out_edges
        ]
        for i, nd in enumerate(cols[c]):
            for _ in range(3):
                conflict = False
                for e in nd.in_edges:
                    if e.src.col == c - 1:
                        for oy, o_idx in left_out_ports:
                            if o_idx != e.edge_idx and abs(e.y_dst - oy) < 7.0:
                                conflict = True
                                break
                    if conflict:
                        break
                if not conflict:
                    break
                nd.y += 10.0
                for j in range(i + 1, len(cols[c])):
                    min_y_j = cols[c][j - 1].y + cols[c][j - 1].h + NODE_GAP_Y
                    if cols[c][j].y < min_y_j:
                        cols[c][j].y = min_y_j
                _assign_main_ports(cols)

    return GraphLayout(
        col_specs=col_specs,
        cols=cols,
        edges=edges,
        sink_node=sink_node,
        step_idx_to_id=step_idx_to_id,
    )