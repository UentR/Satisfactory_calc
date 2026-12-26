from __future__ import annotations

import copy
from typing import Any

from nicegui import app, ui, run

from satisfactory_calc.core import (
    DEFAULT_UNLIMITED_INPUTS,
    MAP_RESOURCES_LIMITS,
    SAVES_DIR,
    GameData,
    OptimizationResult,
    RecipeFilter,
    build_plan,
    delete_project,
    list_saves,
    load_game_data,
    load_project,
    save_project,
    simplify_plan,
    solve_maximize,
    solve_maximize_rounded,
    solve_target,
)
from satisfactory_calc.graph import generate_svg_graph
from satisfactory_calc.ui.assets import PAN_ZOOM_HEAD
from satisfactory_calc.ui.components import (
    build_buildings_rows,
    build_header,
    build_kpi_row,
    build_sidebar,
    build_tabs,
    render_done_chips,
    render_inputs_panel,
    render_objectives_panel,
    render_tree_list,
)
from satisfactory_calc.ui.formatting import fmt_num

DATA: GameData = load_game_data()

ITEM_OPTIONS: dict[str, str] = dict(
    sorted(((k, v["name"]) for k, v in DATA.items.items()), key=lambda kv: kv[1].lower())
)
ALT_OPTIONS: dict[str, str] = dict(
    sorted(
        ((k, v["name"]) for k, v in DATA.recipes_alternate.items()),
        key=lambda kv: kv[1].lower(),
    )
)
GEN_OPTIONS: dict[str, str] = {
    k: v["name"]
    for k, v in DATA.generators.items()
    if float(v.get("powerProductionMW", 0) or 0) > 0
}
MACHINE_OPTIONS: dict[str, str] = dict(
    sorted(((k, v["name"]) for k, v in DATA.machines.items()), key=lambda kv: kv[1].lower())
)


def _default_state() -> dict[str, Any]:
    return {
        "mode": "Maximiser (poids)",
        "minimize_target": "resources",
        "unlimited_inputs": False,
        "min_power_mw": 0.0,
        "power_weight": 0.0,
        "round_mode": "ceil",
        "sink_raw_inputs": False,
        "allow_alternates": True,
        "custom_alternates": [],
        "allow_converter": False,
        "allow_packaging": False,
        "allowed_generators": list(GEN_OPTIONS.keys()),
        "excluded_machines": [],
        "targets": [{"item": "Desc_IronPlateReinforced_C", "value": 10.0}],
        "weights": [
            {"item": "Desc_IronPlateReinforced_C", "value": 2.0},
            {"item": "Desc_CopperSheet_C", "value": 1.0},
        ],
        "inputs": [
            {"item": "Desc_OreIron_C", "value": 120.0},
            {"item": "Desc_OreCopper_C", "value": 60.0},
            {"item": "Desc_Coal_C", "value": 120.0},
        ],
        "done_steps": [],
        "simplify_done": True,
        "use_map_resources": False,
        "no_nuclear_waste": True,
        "machine_precision": "2",  # "4", "3", "2", "1", "0", "none"
        "sink_surplus_threshold": 1.0,
        "max_somersloops": 0,
        "sloop_max_clock": 2.5,
    }


@ui.page("/")
def index() -> None:
    ui.dark_mode().enable()
    ui.add_head_html(PAN_ZOOM_HEAD)

    state = _default_state()

    runtime: dict[str, Any] = {
        "result": None,
        "plan": None,
        "desired_items": set(),
        "info_note": "",
        "step_idx_to_id": {},
        "loading": False,
        "calculating": False,
        "selected_save": None,
    }

    # --- EN-TÊTE + BARRE DE SAUVEGARDE ---
    header = build_header(
        saves_options=list_saves(),
        on_save=lambda: on_save_click(),
        on_load=lambda: on_load_click(),
        on_delete_save=lambda: on_delete_save_click(),
        on_select_save=lambda val: runtime.__setitem__("selected_save", val),
        on_calculate=lambda: run_calculation(),
        on_quit=app.shutdown,
    )

    # --- PANNEAU LATÉRAL (PARAMÈTRES) ---
    sidebar = build_sidebar(
        state=state,
        alt_options=ALT_OPTIONS,
        gen_options=GEN_OPTIONS,
        machine_options=MACHINE_OPTIONS,
        on_mode_change=lambda val: on_mode_change(val),
        on_set_state=lambda k, v: set_state(k, v),
        on_toggle_map_resources=lambda val: on_toggle_map_resources(val),
        on_toggle_unlimited=lambda val: on_toggle_unlimited(val),
        on_clear_inputs=lambda: clear_inputs(),
        on_add_input_row=lambda: add_input_row(),
        on_calculate=lambda: run_calculation(),
    )

    # --- ZONE PRINCIPALE ---
    with ui.column().classes("w-full p-4 gap-3"):
        status_banner = ui.label("Configure tes entrées puis clique sur Calculer.").classes(
            "text-sm text-gray-300"
        )
        kpis = build_kpi_row()
        tabs = build_tabs(
            state=state,
            on_toggle_simplify=lambda val: on_toggle_simplify(val),
            on_change_sink_threshold=lambda val: on_change_sink_threshold(val),
        )

    # --- GESTION DES ÉVÉNEMENTS ---
    def set_state(key: str, val: Any, refresh_inputs: bool = False) -> None:
        if runtime["loading"]:
            return
        state[key] = val
        if refresh_inputs:
            render_inputs()

    def on_mode_change(new_mode: str) -> None:
        if runtime["loading"]:
            return
        state["mode"] = new_mode
        if new_mode != "Objectif fixe":
            state["unlimited_inputs"] = False
            sidebar.unlimited_switch.set_value(False)
        sidebar.unlimited_switch.set_visibility(new_mode == "Objectif fixe")
        render_objectives()
        render_inputs()

    def on_toggle_simplify(val: bool) -> None:
        if runtime["loading"]:
            return
        state["simplify_done"] = bool(val)
        render_results(reset_view=False)

    def on_change_sink_threshold(val: Any) -> None:
        if runtime["loading"]:
            return
        state["sink_surplus_threshold"] = max(0.0, float(val or 0.0))
        render_results(reset_view=False)

    def toggle_step_done(step_id: str) -> None:
        done_list: list[str] = state["done_steps"]
        if step_id in done_list:
            done_list.remove(step_id)
        else:
            done_list.append(step_id)
        render_results(reset_view=False)

    def clear_all_done_steps() -> None:
        state["done_steps"].clear()
        render_results(reset_view=False)

    def on_graph_step_click(args: Any) -> None:
        idx = args.get("idx") if isinstance(args, dict) else None
        step_id = runtime["step_idx_to_id"].get(idx)
        if step_id:
            toggle_step_done(step_id)

    ui.on("graph_step_click", lambda e: on_graph_step_click(e.args))

    def add_item_row(list_key: str, default_val: float = 1.0) -> None:
        state[list_key].append({"item": "Desc_IronPlate_C", "value": default_val})
        render_objectives()

    def remove_item_row(list_key: str, idx: int) -> None:
        if 0 <= idx < len(state[list_key]):
            state[list_key].pop(idx)
            render_objectives()

    def add_input_row() -> None:
        state["inputs"].append({"item": "Desc_OreIron_C", "value": 120.0})
        render_inputs()

    def remove_input_row(idx: int) -> None:
        if 0 <= idx < len(state["inputs"]):
            state["inputs"].pop(idx)
            render_inputs()

    def on_toggle_map_resources(val: bool) -> None:
        if runtime["loading"]:
            return
        state["use_map_resources"] = bool(val)
        if val and state["unlimited_inputs"]:
            state["unlimited_inputs"] = False
            sidebar.unlimited_switch.set_value(False)
        render_inputs()

    def on_toggle_unlimited(val: bool) -> None:
        if runtime["loading"]:
            return
        state["unlimited_inputs"] = bool(val)
        if val and state["use_map_resources"]:
            state["use_map_resources"] = False
            sidebar.use_map_switch.set_value(False)
        render_inputs()

    def clear_inputs() -> None:
        state["inputs"] = []
        render_inputs()

    # --- RENDU DES PANNEAUX DYNAMIQUES ---
    def render_objectives() -> None:
        render_objectives_panel(
            container=sidebar.objective_container,
            state=state,
            item_options=ITEM_OPTIONS,
            on_set_state=set_state,
            on_add_item_row=add_item_row,
            on_remove_item_row=remove_item_row,
        )

    def render_inputs() -> None:
        render_inputs_panel(
            container=sidebar.inputs_container,
            custom_inputs_actions=sidebar.custom_inputs_actions,
            state=state,
            data=DATA,
            item_options=ITEM_OPTIONS,
            on_remove_input_row=remove_input_row,
        )

    # --- SAUVEGARDE / CHARGEMENT ---
    def refresh_saves_dropdown(selected: str | None = None) -> None:
        opts = list_saves()
        header.save_select.options = opts
        header.save_select.set_value(selected if selected in opts else None)
        header.save_select.update()

    def on_save_click() -> None:
        name = (header.save_name_input.value or "").strip()
        if not name:
            name = f"Plan_{state['mode']}"
            header.save_name_input.set_value(name)
        stem = save_project(
            name=name,
            ui_state=state,
            result=runtime["result"],
            desired_items=runtime["desired_items"],
            info_note=runtime["info_note"],
        )
        refresh_saves_dropdown(selected=stem)
        ui.notify(f"Sauvegardé dans {SAVES_DIR / f'{stem}.json'}", type="positive")

    def on_load_click() -> None:
        stem = runtime["selected_save"] or header.save_select.value
        if not stem:
            ui.notify("Choisis d'abord une sauvegarde dans la liste.", type="warning")
            return
        try:
            loaded = load_project(stem, DATA)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
            return

        runtime["loading"] = True
        try:
            defaults = _default_state()
            saved_state = loaded.get("state", {})
            # Les champs obsolètes éventuels (ex: belt_tier / pipe_tier) sont ignorés proprement.
            for k, default_val in defaults.items():
                state[k] = copy.deepcopy(saved_state.get(k, default_val))

            header.save_name_input.set_value(loaded.get("name", stem))
            sidebar.mode_select.set_value(state["mode"])
            sidebar.unlimited_switch.set_value(state["unlimited_inputs"])
            sidebar.unlimited_switch.set_visibility(state["mode"] == "Objectif fixe")
            sidebar.use_map_switch.set_value(state["use_map_resources"])
            sidebar.no_waste_switch.set_value(state["no_nuclear_waste"])
            sidebar.machine_precision_select.set_value(state["machine_precision"])
            sidebar.max_somersloops_input.set_value(state["max_somersloops"])
            sidebar.sloop_clock_select.set_value(state["sloop_max_clock"])
            sidebar.allow_alt_switch.set_value(state["allow_alternates"])
            sidebar.custom_alt_select.set_value(state["custom_alternates"])
            sidebar.allow_conv_switch.set_value(state["allow_converter"])
            sidebar.allow_pack_switch.set_value(state["allow_packaging"])
            sidebar.allowed_gen_select.set_value(state["allowed_generators"])
            sidebar.excluded_mach_select.set_value(state["excluded_machines"])
            tabs.simplify_switch.set_value(state["simplify_done"])
            tabs.sink_thresh_input.set_value(state["sink_surplus_threshold"])

            render_objectives()
            render_inputs()

            res_obj: OptimizationResult | None = loaded.get("result_obj")
            runtime["result"] = res_obj
            runtime["desired_items"] = set(loaded.get("desired_items", []))
            runtime["info_note"] = loaded.get("info_note", "Plan chargé.")
            runtime["plan"] = (
                build_plan(res_obj, DATA, desired_items=runtime["desired_items"])
                if (res_obj and res_obj.success)
                else None
            )
        finally:
            runtime["loading"] = False

        render_results(reset_view=True)
        ui.notify(f"Sauvegarde « {loaded.get('name', stem)} » chargée.", type="positive")

    def on_delete_save_click() -> None:
        stem = runtime["selected_save"] or header.save_select.value
        if not stem:
            return
        delete_project(stem)
        runtime["selected_save"] = None
        refresh_saves_dropdown()
        ui.notify("Sauvegarde supprimée.", type="info")

    # --- CALCUL & RENDU DES RÉSULTATS ---
    async def run_calculation() -> None:
        if runtime["calculating"]:
            ui.notify("Un calcul est déjà en cours...", type="info")
            return

        rf = RecipeFilter(
            allow_alternates=state["allow_alternates"],
            allowed_alternates=set(state["custom_alternates"]) if state["custom_alternates"] else None,
            allow_converter=state["allow_converter"],
            allow_packaging=state["allow_packaging"],
            allowed_generators=set(state["allowed_generators"]),
            excluded_machines=set(state["excluded_machines"]),
            no_nuclear_waste=state["no_nuclear_waste"],
            max_somersloops=int(state["max_somersloops"]),
            sloop_max_clock=float(state["sloop_max_clock"]),
        )

        if state["use_map_resources"]:
            input_limits = {
                k: float(v)
                for k, v in MAP_RESOURCES_LIMITS.items()
                if k not in DEFAULT_UNLIMITED_INPUTS
            }
        else:
            input_limits = {}
            for row in state["inputs"]:
                if row["item"] and row["value"] > 0:
                    input_limits[row["item"]] = input_limits.get(row["item"], 0.0) + float(row["value"])

        mode = state["mode"]
        machine_decimals = (
            None if state["machine_precision"] == "none" else int(state["machine_precision"])
        )
        min_power_mw = float(state["min_power_mw"])
        power_weight = float(state["power_weight"])
        minimize_target = state["minimize_target"]
        unlimited_inputs = bool(state["unlimited_inputs"])
        round_mode = state["round_mode"]
        sink_raw_inputs = bool(state["sink_raw_inputs"])

        targets: dict[str, float] = {}
        for row in state["targets"]:
            if row["item"] and row["value"] > 0:
                targets[row["item"]] = targets.get(row["item"], 0.0) + float(row["value"])

        weights: dict[str, float] = {}
        for row in state["weights"]:
            if row["item"] and row["value"] > 0:
                weights[row["item"]] = weights.get(row["item"], 0.0) + float(row["value"])

        def _solve() -> tuple[OptimizationResult, set[str], str, str | None]:
            warning_msg: str | None = None
            if mode == "Objectif fixe":
                res_out = solve_target(
                    data=DATA,
                    targets=targets,
                    input_limits=None if unlimited_inputs else input_limits,
                    min_power_mw=min_power_mw,
                    recipe_filter=rf,
                    minimize=minimize_target,
                    machine_decimals=machine_decimals,
                )
                return res_out, set(targets.keys()), "Objectif fixe résolu.", warning_msg

            if mode == "Maximiser (poids)":
                if round_mode in {"ceil", "floor"}:
                    cont, r_targets, r_power, res_out = solve_maximize_rounded(
                        data=DATA,
                        input_limits=input_limits,
                        weights=weights,
                        power_weight=power_weight,
                        round_mode=round_mode,
                        min_power_mw=min_power_mw,
                        recipe_filter=rf,
                        machine_decimals=machine_decimals,
                    )
                    note = ""
                    if cont.success and res_out.success:
                        cont_summary = ", ".join(
                            f"{DATA.items[k]['name']}: {cont.outputs_produced.get(k, 0):.2f} -> {int(v)}"
                            for k, v in r_targets.items()
                        )
                        label_mode = "sup" if round_mode == "ceil" else "inf"
                        note = f"Arrondi {label_mode} ({cont_summary or f'{r_power:.0f} MW'})."
                        if res_out.input_overflow:
                            ov_txt = ", ".join(
                                f"+{v:.2f} {DATA.items.get(k, {}).get('name', k)}"
                                for k, v in res_out.input_overflow.items()
                            )
                            note += f" | Surplus requis : {ov_txt}"
                            warning_msg = f"Arrondi sup : dépassement requis ({ov_txt})"
                    return res_out, set(weights.keys()), note, warning_msg

                res_out = solve_maximize(
                    data=DATA,
                    input_limits=input_limits,
                    weights=weights,
                    power_weight=power_weight,
                    min_power_mw=min_power_mw,
                    recipe_filter=rf,
                    machine_decimals=machine_decimals,
                )
                return res_out, set(weights.keys()), "Maximum continu trouvé.", warning_msg

            res_out = solve_maximize(
                data=DATA,
                input_limits=input_limits,
                power_weight=power_weight,
                use_sink_points=True,
                sink_raw_inputs=sink_raw_inputs,
                min_power_mw=min_power_mw,
                recipe_filter=rf,
                machine_decimals=machine_decimals,
            )
            return res_out, set(), "Maximum AWESOME Sink Points trouvé.", warning_msg

        runtime["calculating"] = True
        status_banner.set_text("Calcul en cours (solveur HiGHS)...")
        kpis.obj.set_text("Calcul...")
        try:
            res, desired_items, info_note, warning_msg = await run.io_bound(_solve)
        except Exception as exc:
            status_banner.set_text(f"Erreur : {exc}")
            ui.notify(str(exc), type="negative")
            return
        finally:
            runtime["calculating"] = False

        if warning_msg:
            ui.notify(warning_msg, type="warning")

        runtime["result"] = res
        runtime["desired_items"] = desired_items
        runtime["info_note"] = info_note

        if not res.success:
            runtime["plan"] = None
            status_banner.set_text(f"Aucune solution trouvée : {res.status}")
            kpis.obj.set_text("Infaisable")
            ui.notify("Impossible d'atteindre l'objectif avec ces limites.", type="warning")
            return

        plan = build_plan(res, DATA, desired_items=desired_items)
        runtime["plan"] = plan
        active_ids = {s["id"] for s in plan["steps"]}
        state["done_steps"] = [sid for sid in state["done_steps"] if sid in active_ids]
        render_results(reset_view=True)

    def render_results(reset_view: bool = False) -> None:
        res: OptimizationResult | None = runtime["result"]
        plan: dict | None = runtime["plan"]
        if not res or not res.success or not plan:
            return

        view = simplify_plan(
            plan=plan,
            done_steps=set(state["done_steps"]),
            data=DATA,
            collapse=state["simplify_done"],
        )
        summary = plan["summary"]

        done_count = len(view["valid_done"])
        total_steps = len(plan["steps"])
        status_banner.set_text(
            f"{runtime['info_note']} • Progression : {done_count}/{total_steps} étape(s) faite(s)"
        )
        kpis.obj.set_text(f"{res.objective_value:.2f}" if res.objective_value is not None else "OK")
        prod_mw = float(summary.get("power_produced_mw", 0.0))
        est_mw = float(summary.get("est_power_consumption_mw", 0.0))
        peak_mw = float(summary.get("est_peak_power_mw", 0.0))
        kpis.power.set_text(f"{prod_mw:,.1f} MW")
        peak_txt = f" (pic {peak_mw:,.0f})" if peak_mw > est_mw + 1.0 else ""
        kpis.power_cons.set_text(f"Conso est. : ~{est_mw:,.1f} MW{peak_txt}")
        kpis.power_cons.classes(
            remove="text-gray-400 text-green-400 text-amber-400",
            add=(
                "text-green-400"
                if prod_mw >= est_mw and est_mw > 0
                else ("text-amber-400" if 0.0 < prod_mw < est_mw else "text-gray-400")
            ),
        )

        sloops_used = int(summary.get("somersloops_used", 0))
        sloops_budget = int(state.get("max_somersloops", 0))
        sloop_mw = float(summary.get("sloop_power_consumption_mw", 0.0))
        kpis.somersloops.set_text(f"{sloops_used} / {sloops_budget}")
        kpis.somersloops_sub.set_text(
            f"dont ~{sloop_mw:,.1f} MW sloopées" if sloops_used > 0 else "Aucune amplification"
        )
        kpis.machines.set_text(
            f"{view['remaining_buildings_ceil']} / {summary['total_buildings_ceil']}"
        )
        kpis.sink.set_text(f"{summary['sink_points_per_min']:,.0f} pts/min")

        # Chips des étapes déjà faites
        render_done_chips(
            done_chips_row=tabs.done_chips_row,
            plan=plan,
            view=view,
            done_steps=state["done_steps"],
            on_toggle_step_done=toggle_step_done,
            on_clear_all=clear_all_done_steps,
        )

        # 1. Graphe SVG par étapes
        svg_code, step_idx_to_id = generate_svg_graph(
            plan,
            view,
            DATA,
            fmt_num=fmt_num,
            sink_surplus_threshold=state["sink_surplus_threshold"],
        )
        runtime["step_idx_to_id"] = step_idx_to_id
        tabs.graph_canvas.clear()
        with tabs.graph_canvas:
            try:
                ui.html(svg_code, sanitize=False)
            except TypeError:
                ui.html(svg_code)

        ui.run_javascript(f"window.SatGraph.onRender({'true' if reset_view else 'false'});")

        # 2. Tree list
        render_tree_list(
            tree_container=tabs.tree_container,
            plan=plan,
            view=view,
            on_toggle_step_done=toggle_step_done,
        )

        # 3 & 4. Tables Items et Buildings
        tabs.items_table_ui.rows = plan["items_table"]
        tabs.items_table_ui.update()

        tabs.buildings_table_ui.rows = build_buildings_rows(plan, view)
        tabs.buildings_table_ui.update()

    # Initialisation
    sidebar.unlimited_switch.set_visibility(state["mode"] == "Objectif fixe")
    render_objectives()
    render_inputs()
    ui.timer(0.1, run_calculation, once=True)