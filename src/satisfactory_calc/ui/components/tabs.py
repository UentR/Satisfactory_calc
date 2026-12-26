from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from nicegui import ui

from satisfactory_calc.ui.formatting import fmt_num, format_clock_split


@dataclass
class TabsWidgets:
    simplify_switch: ui.switch
    sink_thresh_input: ui.number
    done_chips_row: ui.row
    graph_canvas: ui.element
    tree_container: ui.column
    items_table_ui: ui.table
    buildings_table_ui: ui.table


def build_tabs(
    state: dict[str, Any],
    on_toggle_simplify: Callable[[bool], None],
    on_change_sink_threshold: Callable[[Any], None],
) -> TabsWidgets:
    with ui.tabs().classes("w-full bg-[#2b2b2b] rounded-t border border-[#3c3c3c]") as tabs:
        tab_graph = ui.tab("Network graph", icon="hub")
        tab_tree = ui.tab("Tree list", icon="format_list_bulleted")
        tab_items = ui.tab("Items", icon="build")
        tab_buildings = ui.tab("Buildings", icon="factory")

    with ui.tab_panels(tabs, value=tab_graph).classes(
        "w-full bg-[#242424] rounded-b border-x border-b border-[#3c3c3c] p-3"
    ):
        # Onglet 1 : Network graph (pan/zoom souris + clic sur cases)
        with ui.tab_panel(tab_graph):
            with ui.row().classes("w-full items-center justify-between mb-2 flex-wrap gap-2"):
                ui.label(
                    "Molette : zoom • Glisser : déplacer • Survol : surligner les flux • Clic sur une machine : marquer Fait / Déplier"
                ).classes("text-xs text-gray-400")
                with ui.row().classes("items-center gap-2"):
                    simplify_switch = ui.switch(
                        "Simplifier les étapes faites",
                        value=state["simplify_done"],
                        on_change=lambda e: on_toggle_simplify(bool(e.value)),
                    ).props("dense color=green")
                    sink_thresh_input = ui.number(
                        label="Surplus → Sink (≤ /min)",
                        value=state["sink_surplus_threshold"],
                        min=0,
                        step=0.1,
                        on_change=lambda e: on_change_sink_threshold(e.value),
                    ).props("dense outlined dark").classes("w-36")
                    ui.button(
                        icon="zoom_out",
                        on_click=lambda: ui.run_javascript("window.SatGraph.zoomBy(0.85)"),
                    ).props("flat dense")
                    ui.html(
                        '<span id="graph-zoom-label" class="text-xs w-10 text-center inline-block">100%</span>'
                    )
                    ui.button(
                        icon="zoom_in",
                        on_click=lambda: ui.run_javascript("window.SatGraph.zoomBy(1.18)"),
                    ).props("flat dense")
                    ui.button(
                        "Ajuster",
                        icon="fit_screen",
                        on_click=lambda: ui.run_javascript("window.SatGraph.fit()"),
                    ).props("flat dense size=sm color=orange")
                    ui.button(
                        "100%",
                        on_click=lambda: ui.run_javascript("window.SatGraph.reset()"),
                    ).props("flat dense size=sm color=grey")

            done_chips_row = ui.row().classes("w-full items-center gap-1 flex-wrap mb-2")

            with ui.element("div").props('id="graph-viewport"').classes("rounded border border-[#353535]"):
                graph_canvas = ui.element("div").props('id="graph-canvas"')

        # Onglet 2 : Tree list
        with ui.tab_panel(tab_tree):
            tree_container = ui.column().classes("w-full gap-2")

        # Onglet 3 : Items
        with ui.tab_panel(tab_items):
            items_table_ui = ui.table(
                columns=[
                    {"name": "name", "label": "Item", "field": "name", "align": "left", "sortable": True},
                    {"name": "role", "label": "Rôle", "field": "role", "align": "left", "sortable": True},
                    {"name": "input", "label": "Entrée", "field": "input", "align": "right", "sortable": True},
                    {"name": "produced", "label": "Produit (brut)", "field": "produced", "align": "right", "sortable": True},
                    {"name": "consumed", "label": "Consommé", "field": "consumed", "align": "right", "sortable": True},
                    {"name": "output", "label": "Sortie nette", "field": "output", "align": "right", "sortable": True},
                    {"name": "unit", "label": "Unité", "field": "unit", "align": "left"},
                    {"name": "sink_points", "label": "Sink pts/min", "field": "sink_points", "align": "right", "sortable": True},
                ],
                rows=[],
                row_key="id",
            ).classes("w-full").props("dense flat bordered")

        # Onglet 4 : Buildings
        with ui.tab_panel(tab_buildings):
            buildings_table_ui = ui.table(
                columns=[
                    {"name": "machine", "label": "Bâtiment", "field": "machine", "align": "left", "sortable": True},
                    {"name": "kind", "label": "Type", "field": "kind", "align": "left", "sortable": True},
                    {"name": "remaining_ceil", "label": "Restant à poser", "field": "remaining_ceil", "align": "right", "sortable": True},
                    {"name": "remaining_exact", "label": "Restant (100%)", "field": "remaining_exact", "align": "right", "sortable": True},
                    {"name": "ceil_count", "label": "Total (entier)", "field": "ceil_count", "align": "right", "sortable": True},
                    {"name": "somersloops", "label": "Sloops", "field": "somersloops", "align": "right", "sortable": True},
                    {"name": "est_power_mw", "label": "Conso est. (MW)", "field": "est_power_mw", "align": "right", "sortable": True},
                    {"name": "details", "label": "Détail (✓ fait, ↳ inclus)", "field": "details", "align": "left"},
                ],
                rows=[],
                row_key="machine",
            ).classes("w-full").props("dense flat bordered")

    return TabsWidgets(
        simplify_switch=simplify_switch,
        sink_thresh_input=sink_thresh_input,
        done_chips_row=done_chips_row,
        graph_canvas=graph_canvas,
        tree_container=tree_container,
        items_table_ui=items_table_ui,
        buildings_table_ui=buildings_table_ui,
    )


def render_done_chips(
    done_chips_row: ui.row,
    plan: dict,
    view: dict,
    done_steps: list[str],
    on_toggle_step_done: Callable[[str], None],
    on_clear_all: Callable[[], None],
) -> None:
    done_chips_row.clear()
    if not view["valid_done"]:
        return

    step_by_id = {s["id"]: s for s in plan["steps"]}
    with done_chips_row:
        ui.label("Fait ✓ (clic pour remettre en non fait) :").classes("text-xs text-green-300")
        for sid in done_steps:
            s = step_by_id.get(sid)
            if not s:
                continue
            ui.chip(
                s["name"],
                icon="check_circle",
                color="green-9",
                text_color="white",
                on_click=lambda _, step_id=sid: on_toggle_step_done(step_id),
            ).props("dense clickable")
        ui.button(
            "Tout déplier",
            on_click=on_clear_all,
        ).props("flat dense size=xs color=grey")


def render_tree_list(
    tree_container: ui.column,
    plan: dict,
    view: dict,
    on_toggle_step_done: Callable[[str], None],
) -> None:
    tree_container.clear()
    with tree_container:
        by_depth: dict[int, list[dict]] = {}
        for s in plan["steps"]:
            by_depth.setdefault(s["depth"], []).append(s)

        for d in sorted(by_depth.keys()):
            ui.label(f"Étape {d + 1}").classes("text-xs font-bold uppercase text-orange-400 mt-2")
            for s in by_depth[d]:
                sid = s["id"]
                is_done = sid in view["valid_done"]
                is_hidden = sid in view["hidden_step_ids"]
                sloops_here = int(s.get("somersloops_used", 0))
                max_clock = float(s.get("max_clock", 1.0))
                phys_m = int(s.get("physical_machines", math.ceil(s["machines"] - 1e-9)))
                est_mw = float(s.get("est_power_mw", 0.0))

                card_cls = "w-full p-3 border rounded "
                if is_done:
                    card_cls += "bg-[#1a2e20] border-green-600"
                elif is_hidden:
                    card_cls += "bg-[#232323] border-[#333] opacity-55"
                elif sloops_here > 0:
                    card_cls += "bg-[#251c2c] border-purple-500"
                else:
                    card_cls += "sat-card"

                with ui.card().classes(card_cls):
                    with ui.row().classes("w-full items-center justify-between no-wrap"):
                        with ui.row().classes("items-center gap-2 flex-wrap"):
                            ui.checkbox(
                                value=is_done,
                                on_change=lambda _, step_id=sid: on_toggle_step_done(step_id),
                            ).props("dense color=green")
                            badge = f" (+{s['power_mw']:.1f} MW)" if s["power_mw"] > 0 else ""
                            cycle_tag = " ⟳" if s.get("in_cycle") else ""
                            title = (
                                f"x{fmt_num(s['machines'], 4)} {s['machine_name']} — "
                                f"{s['name']}{badge}{cycle_tag}"
                            )
                            lbl = ui.label(title).classes("font-semibold text-sm")
                            if is_done:
                                lbl.classes("text-green-300")
                            if sloops_here > 0:
                                k_sl = int(s.get("somersloops_per_machine", 0))
                                slots_sl = int(s.get("somersloop_slots", 0))
                                mult_sl = float(s.get("output_mult", 1.0))
                                sl_word = "sloop" if sloops_here == 1 else "sloops"
                                ui.badge(
                                    f"×{fmt_num(mult_sl, 2)} • {sloops_here} {sl_word} ({k_sl}/{slots_sl})",
                                    color="purple-8",
                                ).props("dense")

                        mw_txt = f" • ~{fmt_num(est_mw, 1)} MW" if est_mw > 0 else ""
                        status_txt = (
                            "Fait ✓"
                            if is_done
                            else (
                                "Inclus en amont ↳"
                                if is_hidden
                                else f"{phys_m} bât. ({format_clock_split(s['machines'], max_clock)}){mw_txt}"
                            )
                        )
                        ui.label(status_txt).classes("text-xs text-gray-300")

                    with ui.row().classes("w-full gap-6 text-xs text-gray-300 mt-1 pl-8"):
                        if s["inputs"]:
                            ins = ", ".join(f"{k}: {v}" for k, v in s["inputs"].items())
                            ui.label(f"Entrées : {ins}")
                        if s["outputs"]:
                            outs = ", ".join(f"{k}: {v}" for k, v in s["outputs"].items())
                            ui.label(f"Sorties : {outs}")

def build_buildings_rows(plan: dict, view: dict) -> list[dict]:
    """
    Prépare les lignes de la table Buildings en préservant les préfixes
    ✓ (fait) et ↳ (inclus en amont) avec le détail des réglages d'horloge et Somersloops.
    """
    valid_done: set[str] = view["valid_done"]
    hidden_step_ids: set[str] = view["hidden_step_ids"]

    details_by_machine: dict[str, list[str]] = {}
    for s in plan["steps"]:
        sid = s["id"]
        prefix = "✓ " if sid in valid_done else ("↳ " if sid in hidden_step_ids else "")
        m_name = s["machine_name"]
        clock_txt = format_clock_split(s["machines"], float(s.get("max_clock", 1.0)))
        sloops_here = int(s.get("somersloops_used", 0))
        sl_tag = (
            f" (×{fmt_num(float(s.get('output_mult', 1.0)), 2)}, {sloops_here} sloops)"
            if sloops_here > 0
            else ""
        )
        details_by_machine.setdefault(m_name, []).append(
            f"{prefix}{s['name']} [{clock_txt}]{sl_tag}"
        )

    rows: list[dict] = []
    for row in view.get("buildings_table", plan["buildings_table"]):
        r_copy = dict(row)
        r_copy["exact_count"] = fmt_num(float(row["exact_count"]), 4)
        r_copy["somersloops"] = int(row.get("somersloops", 0))
        r_copy["est_power_mw"] = round(float(row.get("est_power_mw", 0.0)), 1)
        if row["machine"] in details_by_machine:
            r_copy["details"] = "  •  ".join(details_by_machine[row["machine"]])
        rows.append(r_copy)
    return rows