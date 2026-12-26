from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable

from satisfactory_calc.core.model import GameData

# Capacités officielles Satisfactory 1.0 (items/min ou m³/min)
BELT_TIERS: dict[str, tuple[str, float]] = {
    "mk1": ("Belt Mk.1", 60.0),
    "mk2": ("Belt Mk.2", 120.0),
    "mk3": ("Belt Mk.3", 270.0),
    "mk4": ("Belt Mk.4", 480.0),
    "mk5": ("Belt Mk.5", 780.0),
    "mk6": ("Belt Mk.6", 1200.0),
}

PIPE_TIERS: dict[str, tuple[str, float]] = {
    "mk1": ("Pipe Mk.1", 300.0),
    "mk2": ("Pipe Mk.2", 600.0),
    "mk2_safe": ("Pipe Mk.2 (550 safe)", 550.0),
}

BELT_SHORT_LABELS: dict[str, str] = {
    "mk1": "Mk.1",
    "mk2": "Mk.2",
    "mk3": "Mk.3",
    "mk4": "Mk.4",
    "mk5": "Mk.5",
    "mk6": "Mk.6",
}

PIPE_SHORT_LABELS: dict[str, str] = {
    "mk1": "Pipe Mk.1",
    "mk2": "Pipe Mk.2",
    "mk2_safe": "Pipe Mk.2*",
}


def _default_fmt_num(val: float, max_dec: int = 2) -> str:
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def is_fluid_item(data: GameData, item_id: str | None = None, unit_hint: str = "") -> bool:
    if item_id and item_id in data.items:
        return data.items[item_id].get("form", "solid") != "solid"
    low_u = unit_hint.lower()
    return ("m³" in low_u) or ("m3" in low_u)


def split_lines(rate: float, cap: float) -> tuple[int, int, float]:
    """
    Décompose un débit en (nb_lignes_total, nb_lignes_pleines, reste_partiel).
    """
    if rate <= 1e-9 or cap <= 1e-9:
        return 0, 0, 0.0
    full = int(math.floor((rate + 1e-9) / cap))
    rem = rate - full * cap
    if rem <= 1e-6:
        rem = 0.0
    total = full + (1 if rem > 0.0 else 0)
    return total, full, rem


def format_line_badge(
    rate: float,
    is_fluid: bool,
    belt_tier: str,
    pipe_tier: str,
) -> tuple[str, str, int]:
    """
    Retourne (badge_court_svg, detail_tooltip, total_lines) pour une arête.
    badge_court_svg est vide si 1 seule ligne suffit.
    """
    if is_fluid:
        full_name, cap = PIPE_TIERS.get(pipe_tier, PIPE_TIERS["mk2"])
        short_name = PIPE_SHORT_LABELS.get(pipe_tier, "Pipe")
        unit = "m³/min"
    else:
        full_name, cap = BELT_TIERS.get(belt_tier, BELT_TIERS["mk5"])
        short_name = BELT_SHORT_LABELS.get(belt_tier, "Belt")
        unit = "/min"

    total, full, rem = split_lines(rate, cap)
    if total <= 1:
        tooltip = f"1× {full_name} ({_default_fmt_num(rate, 2)} / {cap:.0f} {unit})"
        return "", tooltip, total

    badge = f"{total}× {short_name}"
    if rem > 1e-6:
        detail = f"{full} pleine{'s' if full > 1 else ''} ({cap:.0f}) + 1× {_default_fmt_num(rem, 2)} {unit}"
    else:
        detail = f"{full} pleine{'s' if full > 1 else ''} ({cap:.0f} {unit})"
    tooltip = f"{total}× {full_name} ({detail})"
    return badge, tooltip, total


def _resolve_edge_item_id(
    edge: dict,
    data: GameData,
    name_to_id: dict[str, str],
) -> str | None:
    if edge.get("item"):
        return str(edge["item"])
    if edge.get("item_id"):
        return str(edge["item_id"])
    frm = str(edge.get("from", ""))
    to = str(edge.get("to", ""))
    if frm.startswith("IN::"):
        return frm.removeprefix("IN::")
    if to.startswith("OUT::"):
        return to.removeprefix("OUT::")
    return name_to_id.get(str(edge.get("item_name", "")).lower())


def _is_minor_surplus(
    item_id: str | None,
    total_out_qty: float,
    desired: set[str],
    total_sink_pts: float,
    threshold: float,
    data: GameData,
) -> bool:
    if threshold <= 0.0 or not item_id:
        return False
    if item_id in desired:
        return False
    if total_out_qty > threshold + 1e-9:
        return False
    if not desired and total_sink_pts > 0.0:
        item_pts = float(data.items.get(item_id, {}).get("sinkPoints", 0.0) or 0.0) * total_out_qty
        if item_pts >= 0.01 * total_sink_pts:
            return False
    return True


def _compute_inter_step_hardware(
    edges: list[dict],
    outputs_map: dict[str, float],
    desired: set[str],
    total_sink_pts: float,
    sink_surplus_threshold: float,
    belt_cap: float,
    pipe_cap: float,
    belt_name: str,
    pipe_name: str,
    data: GameData,
    name_to_id: dict[str, str],
    node_labels: dict[str, str],
    fmt: Callable[[float, int], str],
    build_rows: bool = False,
) -> dict:
    """
    Calcule le routage inter-étapes (lignes pleines directes vs dérivations manifold),
    la quincaillerie inter-étapes, les jonctions VIP et (optionnellement) les lignes du tableau Logistique.
    """
    # Regroupement des arêtes par (source, item) et (destination, item)
    by_src_item: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_dst_item: dict[tuple[str, str], list[dict]] = defaultdict(list)

    enriched: list[dict] = []
    sink_items_seen: set[str] = set()

    for e in edges:
        item_id = _resolve_edge_item_id(e, data, name_to_id)
        item_key = item_id or str(e.get("item_name", ""))
        item_name = str(e.get("item_name") or data.items.get(item_id or "", {}).get("name", item_key))
        unit = str(e.get("unit", "/min"))
        rate = float(e.get("rate", 0.0))
        fluid = is_fluid_item(data, item_id, unit)
        cap = pipe_cap if fluid else belt_cap
        lines, full_lines, rem = split_lines(rate, cap)

        to_key = str(e.get("to", ""))
        is_sink = False
        if to_key.startswith("OUT::"):
            out_id = to_key.removeprefix("OUT::")
            out_qty = float(outputs_map.get(out_id, rate))
            if _is_minor_surplus(out_id, out_qty, desired, total_sink_pts, sink_surplus_threshold, data):
                is_sink = True
                sink_items_seen.add(out_id)

        rec = {
            "from": str(e.get("from", "")),
            "to": "SINK::SURPLUS" if is_sink else to_key,
            "item_id": item_id,
            "item_key": item_key,
            "item_name": item_name,
            "unit": unit,
            "rate": rate,
            "is_fluid": fluid,
            "cap": cap,
            "lines": lines,
            "full_lines": full_lines,
            "rem": rem,
            "is_sink": is_sink,
        }
        enriched.append(rec)
        by_src_item[(rec["from"], item_key)].append(rec)
        if not is_sink:
            by_dst_item[(rec["to"], item_key)].append(rec)

    inter_splitters = 0
    inter_mergers = 0
    smart_splitters = 0
    inter_junctions = 0
    vip_warnings: list[str] = []
    vip_step_ids: set[str] = set()

    # 1. Côté sorties de chaque source (partage des lignes partielles + Overflow Sink)
    src_shared_flags: set[tuple[str, str]] = set()
    for (src_key, item_key), group in by_src_item.items():
        fluid = group[0]["is_fluid"]
        cap = group[0]["cap"]
        has_sink_branch = any(g["is_sink"] for g in group)
        if has_sink_branch and not fluid:
            smart_splitters += 1

        rem_branches = [g for g in group if g["rem"] > 1e-6 and not g["is_sink"]]
        if len(rem_branches) > 1:
            src_shared_flags.add((src_key, item_key))
            rem_total = sum(g["rem"] for g in rem_branches)
            l_rem = max(1, int(math.ceil((rem_total - 1e-9) / cap)))
            extra_branches = max(0, len(rem_branches) - l_rem)
            if fluid:
                inter_junctions += extra_branches
            else:
                # En manifold, chaque splitter 1->3 ajoute jusqu'à 2 sorties ; on compte 1 splitter par dérivation au minimum
                inter_splitters += max(1, math.ceil(extra_branches / 2))

    # 2. Côté entrées de chaque destination (fusion de sources multiples + détection VIP)
    dst_merged_flags: set[tuple[str, str]] = set()
    for (dst_key, item_key), group in by_dst_item.items():
        fluid = group[0]["is_fluid"]
        cap = group[0]["cap"]
        rem_in = [g for g in group if g["rem"] > 1e-6]
        if len(rem_in) > 1:
            dst_merged_flags.add((dst_key, item_key))
            rem_total = sum(g["rem"] for g in rem_in)
            l_in = max(1, int(math.ceil((rem_total - 1e-9) / cap)))
            extra_in = max(0, len(rem_in) - l_in)
            if fluid:
                inter_junctions += max(1, extra_in)
            else:
                inter_mergers += max(1, math.ceil(extra_in / 2))

        # Jonction VIP si un fluide provient à la fois d'une entrée fraîche (IN::) et d'un recyclage (ACT::)
        if fluid and dst_key.startswith("ACT::"):
            has_fresh = any(g["from"].startswith("IN::") for g in group)
            has_recycled = any(g["from"].startswith("ACT::") for g in group)
            if has_fresh and has_recycled:
                step_id = dst_key.removeprefix("ACT::")
                vip_step_ids.add(step_id)
                dst_label = node_labels.get(dst_key, step_id)
                vip_warnings.append(
                    f"Jonction VIP recommandée sur « {dst_label} » ({group[0]['item_name']}) : "
                    f"raccorder le fluide recyclé sur l'entrée basse prioritaire et l'apport frais par-dessus."
                )

    # 3. Tableau détaillé des flux (pour l'onglet Logistique)
    flows_table: list[dict] = []
    if build_rows:
        for idx, rec in enumerate(enriched, start=1):
            tier_label = pipe_name if rec["is_fluid"] else belt_name
            lines = rec["lines"]
            full_l = rec["full_lines"]
            rem = rec["rem"]
            unit = rec["unit"]
            cap_str = fmt(rec["cap"], 0)

            lines_txt = f"{lines}× {tier_label}"

            if rec["is_sink"]:
                if rec["is_fluid"]:
                    routing_txt = f"Surplus fluide ({fmt(rec['rate'], 4)} {unit}) — à consommer ou packager"
                else:
                    routing_txt = (
                        f"Smart Splitter (Overflow → AWESOME Sink) • {fmt(rec['rate'], 4)} {unit}"
                    )
            else:
                parts: list[str] = []
                if full_l > 0:
                    parts.append(
                        f"{full_l} ligne{'s' if full_l > 1 else ''} pleine{'s' if full_l > 1 else ''} directe{'s' if full_l > 1 else ''} ({cap_str} {unit})"
                    )
                if rem > 1e-6:
                    is_split = (rec["from"], rec["item_key"]) in src_shared_flags
                    is_merged = (rec["to"], rec["item_key"]) in dst_merged_flags
                    if is_split and is_merged:
                        note = "ligne partagée (splitter + merger manifold)"
                    elif is_split:
                        note = "à dériver en manifold depuis la ligne partagée"
                    elif is_merged:
                        note = "à fusionner en manifold à l'arrivée"
                    else:
                        note = "ligne directe"
                    parts.append(f"1× {fmt(rem, 2)} {unit} ({note})")
                routing_txt = " + ".join(parts) if parts else "—"

                if rec["is_fluid"] and rec["to"].startswith("ACT::"):
                    if rec["to"].removeprefix("ACT::") in vip_step_ids:
                        routing_txt += " • ⚠ VIP"

            flows_table.append(
                {
                    "id": idx,
                    "item": rec["item_name"],
                    "medium": "Tuyau" if rec["is_fluid"] else "Convoyeur",
                    "source": node_labels.get(rec["from"], rec["from"]),
                    "destination": "AWESOME Sink (surplus)" if rec["is_sink"] else node_labels.get(rec["to"], rec["to"]),
                    "rate": round(rec["rate"], 4),
                    "rate_str": f"{fmt(rec['rate'], 4 if rec['rate'] < 1 else 2)} {unit}",
                    "lines_count": lines,
                    "lines_str": lines_txt,
                    "routing": routing_txt,
                }
            )
        flows_table.sort(key=lambda r: (-r["lines_count"], -r["rate"], r["item"].lower()))

    return {
        "inter_splitters": inter_splitters,
        "inter_mergers": inter_mergers,
        "smart_splitters": smart_splitters,
        "inter_junctions": inter_junctions,
        "sink_count": 1 if sink_items_seen else 0,
        "vip_warnings": vip_warnings,
        "vip_step_ids": vip_step_ids,
        "flows_table": flows_table,
    }


def compute_logistics(
    plan: dict,
    view: dict,
    data: GameData,
    belt_tier: str = "mk5",
    pipe_tier: str = "mk2",
    sink_surplus_threshold: float = 1.0,
    fmt_num: Callable[[float, int], str] | None = None,
) -> dict:
    """
    Calcule toute la logistique manifold d'un plan :
    - Découpage en rangées max par étape + splitters/mergers/jonctions locaux
    - Routage inter-étapes (lignes pleines directes vs lignes partagées en manifold)
    - Totaux (Total vs Restant) à injecter dans Buildings et l'onglet Logistique
    """
    fmt = fmt_num or _default_fmt_num
    belt_name, belt_cap = BELT_TIERS.get(belt_tier, BELT_TIERS["mk5"])
    pipe_name, pipe_cap = PIPE_TIERS.get(pipe_tier, PIPE_TIERS["mk2"])

    steps: list[dict] = plan.get("steps", [])
    desired: set[str] = set(plan.get("desired_items", set()))
    total_sink_pts = float(plan.get("summary", {}).get("sink_points_per_min", 0.0) or 0.0)
    visible_step_ids = {s["id"] for s in view.get("visible_steps", [])}
    valid_done = set(view.get("valid_done", set()))

    name_to_id = {v.get("name", "").lower(): k for k, v in data.items.items()}

    # Libellés lisibles de chaque nœud pour le tableau Logistique
    node_labels: dict[str, str] = {}
    for item_id, info in data.items.items():
        nm = info.get("name", item_id)
        node_labels[f"IN::{item_id}"] = f"Entrée : {nm}"
        node_labels[f"OUT::{item_id}"] = f"Sortie : {nm}"
    for s in steps:
        node_labels[f"ACT::{s['id']}"] = f"{s['name']} (Étape {int(s['depth']) + 1})"

    # 1. Analyse manifold par étape
    step_logistics: dict[str, dict] = {}
    capacity_warnings: list[str] = []

    tot_step_splitters = 0
    tot_step_mergers = 0
    tot_step_junctions = 0
    rem_step_splitters = 0
    rem_step_mergers = 0
    rem_step_junctions = 0

    for s in steps:
        sid = s["id"]
        machines = float(s.get("machines", 0.0))
        m_ceil = math.ceil(machines - 1e-9)
        is_remaining = (sid in visible_step_ids) and (sid not in valid_done)

        if machines <= 1e-9 or m_ceil <= 0:
            continue

        s_splitters = 0
        s_mergers = 0
        s_junctions = 0
        max_mach_per_row: int | None = None
        limiting_item = ""
        step_warns: list[str] = []
        in_lines_summary: list[str] = []
        out_lines_summary: list[str] = []

        # Entrées de l'étape
        for item_id, total_rate in s.get("raw_in", {}).items():
            rate = float(total_rate)
            if rate <= 1e-9:
                continue
            item_name = data.items.get(item_id, {}).get("name", item_id)
            fluid = is_fluid_item(data, item_id)
            cap = pipe_cap if fluid else belt_cap
            tier_lbl = pipe_name if fluid else belt_name

            per_mach = rate / machines
            lines, _, _ = split_lines(rate, cap)
            if lines > 1:
                in_lines_summary.append(f"{item_name}: {lines}× {tier_lbl}")

            if per_mach > cap + 1e-9:
                msg = f"{s['name']} : entrée {item_name} ({fmt(per_mach, 2)}/mach) > {tier_lbl} ({cap:.0f})"
                step_warns.append(msg)
                if is_remaining:
                    capacity_warnings.append(msg)
                mach_limit = 0
            else:
                mach_limit = int(math.floor((cap + 1e-9) / per_mach)) if per_mach > 1e-9 else m_ceil

            if max_mach_per_row is None or mach_limit < max_mach_per_row:
                max_mach_per_row = mach_limit
                limiting_item = item_name

            hw = max(0, m_ceil - lines)
            if fluid:
                s_junctions += hw
            else:
                s_splitters += hw

        # Sorties de l'étape
        for item_id, total_rate in s.get("raw_out", {}).items():
            rate = float(total_rate)
            if rate <= 1e-9:
                continue
            item_name = data.items.get(item_id, {}).get("name", item_id)
            fluid = is_fluid_item(data, item_id)
            cap = pipe_cap if fluid else belt_cap
            tier_lbl = pipe_name if fluid else belt_name

            per_mach = rate / machines
            lines, _, _ = split_lines(rate, cap)
            if lines > 1:
                out_lines_summary.append(f"{item_name}: {lines}× {tier_lbl}")

            if per_mach > cap + 1e-9:
                msg = f"{s['name']} : sortie {item_name} ({fmt(per_mach, 2)}/mach) > {tier_lbl} ({cap:.0f})"
                step_warns.append(msg)
                if is_remaining:
                    capacity_warnings.append(msg)
                mach_limit = 0
            else:
                mach_limit = int(math.floor((cap + 1e-9) / per_mach)) if per_mach > 1e-9 else m_ceil

            if max_mach_per_row is None or mach_limit < max_mach_per_row:
                max_mach_per_row = mach_limit
                limiting_item = item_name

            hw = max(0, m_ceil - lines)
            if fluid:
                s_junctions += hw
            else:
                s_mergers += hw

        # Texte de découpage en rangées (manifold)
        if max_mach_per_row is None or max_mach_per_row >= m_ceil:
            row_split_txt = f"1 rangée de {m_ceil} bât."
        elif max_mach_per_row <= 0:
            row_split_txt = f"⚠ Capacité dépassée sur 1 machine ({limiting_item})"
        else:
            full_rows = int(math.floor((machines + 1e-9) / max_mach_per_row))
            rem_mach = machines - full_rows * max_mach_per_row
            if rem_mach <= 1e-6:
                row_split_txt = f"{full_rows} × {max_mach_per_row} mach. (max/{limiting_item})"
            else:
                row_split_txt = (
                    f"{full_rows} × {max_mach_per_row} mach. + 1 × {fmt(rem_mach, 2)} mach. "
                    f"(limité par {limiting_item})"
                )

        hw_parts: list[str] = []
        if s_splitters:
            hw_parts.append(f"{s_splitters} Splitter{'s' if s_splitters > 1 else ''}")
        if s_mergers:
            hw_parts.append(f"{s_mergers} Merger{'s' if s_mergers > 1 else ''}")
        if s_junctions:
            hw_parts.append(f"{s_junctions} Jonction{'s' if s_junctions > 1 else ''} tuyau")

        step_logistics[sid] = {
            "row_split": row_split_txt,
            "max_per_row": max_mach_per_row,
            "limiting_item": limiting_item,
            "splitters": s_splitters,
            "mergers": s_mergers,
            "junctions": s_junctions,
            "hw_summary": " • ".join(hw_parts) if hw_parts else "Direct (0 splitter/jonction)",
            "in_lines": in_lines_summary,
            "out_lines": out_lines_summary,
            "warnings": step_warns,
            "needs_vip": False,
        }

        tot_step_splitters += s_splitters
        tot_step_mergers += s_mergers
        tot_step_junctions += s_junctions
        if is_remaining:
            rem_step_splitters += s_splitters
            rem_step_mergers += s_mergers
            rem_step_junctions += s_junctions

    # 2. Routage inter-étapes : plan complet (Total) vs vue active (Restant + tableau Logistique)
    plan_outputs_map: dict[str, float] = defaultdict(float)
    for e in plan.get("edges", []):
        if str(e.get("to", "")).startswith("OUT::"):
            plan_outputs_map[str(e["to"]).removeprefix("OUT::")] += float(e.get("rate", 0.0))

    tot_inter = _compute_inter_step_hardware(
        edges=plan.get("edges", []),
        outputs_map=plan_outputs_map,
        desired=desired,
        total_sink_pts=total_sink_pts,
        sink_surplus_threshold=sink_surplus_threshold,
        belt_cap=belt_cap,
        pipe_cap=pipe_cap,
        belt_name=belt_name,
        pipe_name=pipe_name,
        data=data,
        name_to_id=name_to_id,
        node_labels=node_labels,
        fmt=fmt,
        build_rows=False,
    )

    rem_inter = _compute_inter_step_hardware(
        edges=view.get("visible_edges", []),
        outputs_map=view.get("visible_outputs", {}),
        desired=desired,
        total_sink_pts=total_sink_pts,
        sink_surplus_threshold=sink_surplus_threshold,
        belt_cap=belt_cap,
        pipe_cap=pipe_cap,
        belt_name=belt_name,
        pipe_name=pipe_name,
        data=data,
        name_to_id=name_to_id,
        node_labels=node_labels,
        fmt=fmt,
        build_rows=True,
    )

    for sid in rem_inter["vip_step_ids"]:
        if sid in step_logistics:
            step_logistics[sid]["needs_vip"] = True

    # 3. Totaux & lignes à injecter dans Buildings
    totals = {
        "splitters_total": tot_step_splitters + tot_inter["inter_splitters"],
        "splitters_rem": rem_step_splitters + rem_inter["inter_splitters"],
        "mergers_total": tot_step_mergers + tot_inter["inter_mergers"],
        "mergers_rem": rem_step_mergers + rem_inter["inter_mergers"],
        "smart_splitters_total": tot_inter["smart_splitters"],
        "smart_splitters_rem": rem_inter["smart_splitters"],
        "junctions_total": tot_step_junctions + tot_inter["inter_junctions"],
        "junctions_rem": rem_step_junctions + rem_inter["inter_junctions"],
        "sinks_total": tot_inter["sink_count"],
        "sinks_rem": rem_inter["sink_count"],
    }

    hardware_rows: list[dict] = []
    if totals["splitters_total"] > 0:
        hardware_rows.append(
            {
                "machine": f"Conveyor Splitter ({belt_name})",
                "kind": "Logistique",
                "remaining_ceil": totals["splitters_rem"],
                "remaining_exact": totals["splitters_rem"],
                "exact_count": str(totals["splitters_total"]),
                "ceil_count": totals["splitters_total"],
                "details": f"Manifolds : {rem_step_splitters} • Dérivations entre étapes : {rem_inter['inter_splitters']}",
            }
        )
    if totals["mergers_total"] > 0:
        hardware_rows.append(
            {
                "machine": f"Conveyor Merger ({belt_name})",
                "kind": "Logistique",
                "remaining_ceil": totals["mergers_rem"],
                "remaining_exact": totals["mergers_rem"],
                "exact_count": str(totals["mergers_total"]),
                "ceil_count": totals["mergers_total"],
                "details": f"Manifolds : {rem_step_mergers} • Fusions entre étapes : {rem_inter['inter_mergers']}",
            }
        )
    if totals["smart_splitters_total"] > 0:
        hardware_rows.append(
            {
                "machine": "Smart Splitter (Overflow → Sink)",
                "kind": "Logistique",
                "remaining_ceil": totals["smart_splitters_rem"],
                "remaining_exact": totals["smart_splitters_rem"],
                "exact_count": str(totals["smart_splitters_total"]),
                "ceil_count": totals["smart_splitters_total"],
                "details": f"Évacuation des surplus négligeables (≤ {fmt(sink_surplus_threshold, 2)} /min)",
            }
        )
    if totals["junctions_total"] > 0:
        hardware_rows.append(
            {
                "machine": f"Pipeline Junction Cross ({pipe_name})",
                "kind": "Logistique",
                "remaining_ceil": totals["junctions_rem"],
                "remaining_exact": totals["junctions_rem"],
                "exact_count": str(totals["junctions_total"]),
                "ceil_count": totals["junctions_total"],
                "details": f"Manifolds tuyaux : {rem_step_junctions} • Inter-étapes : {rem_inter['inter_junctions']}",
            }
        )
    if totals["sinks_total"] > 0:
        hardware_rows.append(
            {
                "machine": "AWESOME Sink (surplus)",
                "kind": "Logistique",
                "remaining_ceil": totals["sinks_rem"],
                "remaining_exact": totals["sinks_rem"],
                "exact_count": str(totals["sinks_total"]),
                "ceil_count": totals["sinks_total"],
                "details": "Récupération des petits surplus de fin de ligne",
            }
        )

    return {
        "belt_name": belt_name,
        "belt_cap": belt_cap,
        "pipe_name": pipe_name,
        "pipe_cap": pipe_cap,
        "step_logistics": step_logistics,
        "flows_table": rem_inter["flows_table"],
        "hardware_rows": hardware_rows,
        "totals": totals,
        "capacity_warnings": capacity_warnings,
        "vip_warnings": rem_inter["vip_warnings"],
    }