from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from nicegui import ui

from satisfactory_calc.core import (
    DEFAULT_UNLIMITED_INPUTS,
    MAP_RESOURCES_LIMITS,
    GameData,
    get_item_unit,
    MAP_MAX_SOMERSLOOPS,
)

MACHINE_PRECISION_OPTIONS: dict[str, str] = {
    "4": "4 décimales (pas de 0,01 %)",
    "3": "3 décimales (pas de 0,1 % — recommandé)",
    "2": "2 décimales (pas de 1 %)",
    "1": "1 décimale (pas de 10 %)",
    "0": "Machines entières (100 % uniquement)",
    "none": "Continu (flottant brut)",
}

SLOOP_CLOCK_OPTIONS: dict[float, str] = {
    2.5: "250 % (3 Shards)",
    1.0: "100 % (sans shard)",
}

@dataclass
class SidebarWidgets:
    mode_select: ui.select
    objective_container: ui.column
    custom_inputs_actions: ui.row
    use_map_switch: ui.switch
    unlimited_switch: ui.switch
    inputs_container: ui.column
    allow_alt_switch: ui.switch
    custom_alt_select: ui.select
    allow_conv_switch: ui.switch
    allow_pack_switch: ui.switch
    no_waste_switch: ui.switch
    machine_precision_select: ui.select
    allowed_gen_select: ui.select
    excluded_mach_select: ui.select
    max_somersloops_input: ui.number
    sloop_clock_select: ui.select


def build_sidebar(
    state: dict[str, Any],
    alt_options: dict[str, str],
    gen_options: dict[str, str],
    machine_options: dict[str, str],
    on_mode_change: Callable[[str], None],
    on_set_state: Callable[[str, Any], None],
    on_toggle_map_resources: Callable[[bool], None],
    on_toggle_unlimited: Callable[[bool], None],
    on_clear_inputs: Callable[[], None],
    on_add_input_row: Callable[[], None],
    on_calculate: Callable[[], None],
) -> SidebarWidgets:
    with ui.left_drawer(value=True, fixed=False).props("width=370 bordered").classes(
        "bg-[#242424] p-3 gap-3"
    ):
        ui.label("1. Mode de calcul").classes("text-sm font-bold text-orange-400 uppercase")
        mode_select = ui.select(
            options=["Objectif fixe", "Maximiser (poids)", "Maximiser (Sink Points)"],
            value=state["mode"],
            on_change=lambda e: on_mode_change(e.value),
        ).classes("w-full").props("dense outlined")

        objective_container = ui.column().classes("w-full gap-2")

        ui.separator().classes("my-1")

        with ui.row().classes("w-full items-center justify-between"):
            ui.label("2. Entrées disponibles").classes("text-sm font-bold text-orange-400 uppercase")
            custom_inputs_actions = ui.row().classes("items-center gap-1")
            with custom_inputs_actions:
                ui.button(icon="delete_sweep", on_click=on_clear_inputs).props(
                    "flat dense round size=sm color=grey"
                ).tooltip("Vider les entrées")
                ui.button(icon="add", on_click=on_add_input_row).props(
                    "flat dense round size=sm"
                ).tooltip("Ajouter une ressource")

        use_map_switch = ui.switch(
            "Toutes les ressources de la map",
            value=state["use_map_resources"],
            on_change=lambda e: on_toggle_map_resources(bool(e.value)),
        ).props("dense color=orange")

        unlimited_switch = ui.switch(
            "Ressources brutes illimitées (Objectif fixe)",
            value=state["unlimited_inputs"],
            on_change=lambda e: on_toggle_unlimited(bool(e.value)),
        ).props("dense color=orange")

        ui.label("Eau : illimitée (recyclage prioritaire, prélèvement minimisé).").classes(
            "text-xs text-blue-300"
        )

        inputs_container = ui.column().classes("w-full gap-1")

        ui.separator().classes("my-1")
        
        ui.label("Somersloops (amplification auto)").classes(
            "text-sm font-bold text-purple-300 uppercase"
        )
        with ui.row().classes("w-full gap-2 no-wrap"):
            max_somersloops_input = ui.number(
                label=f"Budget (0–{MAP_MAX_SOMERSLOOPS})",
                value=state["max_somersloops"],
                min=0,
                max=MAP_MAX_SOMERSLOOPS,
                step=1,
                on_change=lambda e: on_set_state(
                    "max_somersloops",
                    int(max(0, min(MAP_MAX_SOMERSLOOPS, e.value or 0))),
                ),
            ).classes("w-1/2").props("dense outlined")

            sloop_clock_select = ui.select(
                options=SLOOP_CLOCK_OPTIONS,
                value=state["sloop_max_clock"],
                label="Cadence sloopée",
                on_change=lambda e: on_set_state("sloop_max_clock", float(e.value)),
            ).classes("w-1/2").props("dense outlined")

        with ui.expansion("3. Filtres (Alternatives, Converter, Générateurs)", icon="tune").classes(
            "w-full bg-[#2b2b2b] rounded border border-[#3c3c3c]"
        ):
            with ui.column().classes("w-full gap-2 p-1"):
                allow_alt_switch = ui.switch(
                    "Autoriser recettes alternatives",
                    value=state["allow_alternates"],
                    on_change=lambda e: on_set_state("allow_alternates", e.value),
                ).props("dense color=orange")

                custom_alt_select = ui.select(
                    options=alt_options,
                    value=state["custom_alternates"],
                    label="Alternatives spécifiques (vide = toutes)",
                    multiple=True,
                    with_input=True,
                    on_change=lambda e: on_set_state("custom_alternates", e.value or []),
                ).classes("w-full").props("dense outlined use-chips clearable")

                allow_conv_switch = ui.switch(
                    "Autoriser le Converter",
                    value=state["allow_converter"],
                    on_change=lambda e: on_set_state("allow_converter", e.value),
                ).props("dense color=orange")

                allow_pack_switch = ui.switch(
                    "Autoriser le Packager",
                    value=state["allow_packaging"],
                    on_change=lambda e: on_set_state("allow_packaging", e.value),
                ).props("dense color=orange")

                no_waste_switch = ui.switch(
                    "Zéro déchet nucléaire (retraiter / sink obligatoire)",
                    value=state["no_nuclear_waste"],
                    on_change=lambda e: on_set_state("no_nuclear_waste", e.value),
                ).props("dense color=green")

                machine_precision_select = ui.select(
                    options=MACHINE_PRECISION_OPTIONS,
                    value=state["machine_precision"],
                    label="Précision du nombre de machines",
                    on_change=lambda e: on_set_state("machine_precision", e.value),
                ).classes("w-full").props("dense outlined")

                allowed_gen_select = ui.select(
                    options=gen_options,
                    value=state["allowed_generators"],
                    label="Générateurs autorisés",
                    multiple=True,
                    on_change=lambda e: on_set_state("allowed_generators", e.value or []),
                ).classes("w-full").props("dense outlined use-chips")

                excluded_mach_select = ui.select(
                    options=machine_options,
                    value=state["excluded_machines"],
                    label="Machines exclues",
                    multiple=True,
                    with_input=True,
                    on_change=lambda e: on_set_state("excluded_machines", e.value or []),
                ).classes("w-full").props("dense outlined use-chips clearable")

        ui.button("Calculer le plan", icon="calculate", on_click=on_calculate).classes(
            "w-full mt-2"
        ).props("color=orange-8 unelevated")

    return SidebarWidgets(
        mode_select=mode_select,
        objective_container=objective_container,
        custom_inputs_actions=custom_inputs_actions,
        use_map_switch=use_map_switch,
        unlimited_switch=unlimited_switch,
        inputs_container=inputs_container,
        allow_alt_switch=allow_alt_switch,
        custom_alt_select=custom_alt_select,
        allow_conv_switch=allow_conv_switch,
        allow_pack_switch=allow_pack_switch,
        no_waste_switch=no_waste_switch,
        machine_precision_select=machine_precision_select,
        allowed_gen_select=allowed_gen_select,
        excluded_mach_select=excluded_mach_select,
        max_somersloops_input=max_somersloops_input,
        sloop_clock_select=sloop_clock_select,
    )


def render_objectives_panel(
    container: ui.column,
    state: dict[str, Any],
    item_options: dict[str, str],
    on_set_state: Callable[[str, Any], None],
    on_add_item_row: Callable[[str, float], None],
    on_remove_item_row: Callable[[str, int], None],
) -> None:
    container.clear()
    mode = state["mode"]
    with container:
        if mode == "Objectif fixe":
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Items ciblés (/min)").classes("text-xs text-gray-300 font-semibold")
                ui.button(icon="add", on_click=lambda: on_add_item_row("targets", 10.0)).props(
                    "flat dense round size=sm"
                )
            for idx, row in enumerate(state["targets"]):
                with ui.row().classes("w-full items-center gap-1 no-wrap"):
                    ui.select(
                        options=item_options,
                        value=row["item"],
                        with_input=True,
                        on_change=lambda e, i=idx: state["targets"][i].__setitem__("item", e.value),
                    ).classes("flex-1").props("dense outlined")
                    ui.number(
                        value=row["value"],
                        min=0,
                        step=1,
                        on_change=lambda e, i=idx: state["targets"][i].__setitem__(
                            "value", float(e.value or 0)
                        ),
                    ).classes("w-20").props("dense outlined")
                    ui.button(
                        icon="close", on_click=lambda _, i=idx: on_remove_item_row("targets", i)
                    ).props("flat dense round size=xs color=grey")

            ui.number(
                label="Puissance cible minimale (MW)",
                value=state["min_power_mw"],
                min=0,
                on_change=lambda e: on_set_state("min_power_mw", float(e.value or 0)),
            ).classes("w-full").props("dense outlined")

            ui.radio(
                options={"resources": "Minimiser ressources", "machines": "Minimiser machines"},
                value=state["minimize_target"],
                on_change=lambda e: on_set_state("minimize_target", e.value),
            ).props("inline dense color=orange")

        elif mode == "Maximiser (poids)":
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Items à maximiser (poids)").classes("text-xs text-gray-300 font-semibold")
                ui.button(icon="add", on_click=lambda: on_add_item_row("weights", 1.0)).props(
                    "flat dense round size=sm"
                )
            for idx, row in enumerate(state["weights"]):
                with ui.row().classes("w-full items-center gap-1 no-wrap"):
                    ui.select(
                        options=item_options,
                        value=row["item"],
                        with_input=True,
                        on_change=lambda e, i=idx: state["weights"][i].__setitem__("item", e.value),
                    ).classes("flex-1").props("dense outlined")
                    ui.number(
                        value=row["value"],
                        min=0,
                        step=0.5,
                        on_change=lambda e, i=idx: state["weights"][i].__setitem__(
                            "value", float(e.value or 0)
                        ),
                    ).classes("w-20").props("dense outlined")
                    ui.button(
                        icon="close", on_click=lambda _, i=idx: on_remove_item_row("weights", i)
                    ).props("flat dense round size=xs color=grey")

            with ui.row().classes("w-full gap-2 no-wrap"):
                ui.number(
                    label="Poids Puissance (MW)",
                    value=state["power_weight"],
                    min=0,
                    step=0.5,
                    on_change=lambda e: on_set_state("power_weight", float(e.value or 0)),
                ).classes("w-1/2").props("dense outlined")
                ui.number(
                    label="Puissance min (MW)",
                    value=state["min_power_mw"],
                    min=0,
                    on_change=lambda e: on_set_state("min_power_mw", float(e.value or 0)),
                ).classes("w-1/2").props("dense outlined")

            ui.select(
                options={
                    "ceil": "Arrondi entier sup (⌈⌉)",
                    "floor": "Arrondi entier inf (⌊⌋)",
                    "none": "Aucun (continu exact)",
                },
                value=state["round_mode"],
                label="Arrondi de production",
                on_change=lambda e: on_set_state("round_mode", e.value),
            ).classes("w-full").props("dense outlined")

        else:
            with ui.row().classes("w-full gap-2 no-wrap"):
                ui.number(
                    label="Puissance min (MW)",
                    value=state["min_power_mw"],
                    min=0,
                    on_change=lambda e: on_set_state("min_power_mw", float(e.value or 0)),
                ).classes("w-1/2").props("dense outlined")
                ui.number(
                    label="Poids Puissance (MW)",
                    value=state["power_weight"],
                    min=0,
                    on_change=lambda e: on_set_state("power_weight", float(e.value or 0)),
                ).classes("w-1/2").props("dense outlined")

            ui.switch(
                "Autoriser le broyage direct des entrées brutes",
                value=state["sink_raw_inputs"],
                on_change=lambda e: on_set_state("sink_raw_inputs", e.value),
            ).props("dense color=orange")


def render_inputs_panel(
    container: ui.column,
    custom_inputs_actions: ui.row,
    state: dict[str, Any],
    data: GameData,
    item_options: dict[str, str],
    on_remove_input_row: Callable[[int], None],
) -> None:
    container.clear()
    is_custom = not state["use_map_resources"] and not (
        state["mode"] == "Objectif fixe" and state["unlimited_inputs"]
    )
    custom_inputs_actions.set_visibility(is_custom)

    if state["mode"] == "Objectif fixe" and state["unlimited_inputs"]:
        with container:
            ui.label("Extraction libre sur les 13 ressources brutes officielles.").classes(
                "text-xs text-gray-400 italic"
            )
        return

    if state["use_map_resources"]:
        map_items = {
            k: v for k, v in MAP_RESOURCES_LIMITS.items() if k not in DEFAULT_UNLIMITED_INPUTS
        }
        with container:
            with ui.expansion(
                f"Map complète active ({len(map_items)} ressources)", icon="public"
            ).classes("w-full bg-[#2b2b2b] rounded border border-[#3c3c3c]").props("dense"):
                with ui.grid(columns=2).classes("w-full gap-x-3 gap-y-1 p-2 text-xs text-gray-300"):
                    for item_id, qty in map_items.items():
                        name = data.items.get(item_id, {}).get("name", item_id)
                        ui.label(name).classes("truncate")
                        ui.label(f"{qty:,.0f} {get_item_unit(data, item_id)}").classes(
                            "text-right text-orange-300 font-mono"
                        )
        return

    with container:
        for idx, row in enumerate(state["inputs"]):
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                ui.select(
                    options=item_options,
                    value=row["item"],
                    with_input=True,
                    on_change=lambda e, i=idx: state["inputs"][i].__setitem__("item", e.value),
                ).classes("flex-1").props("dense outlined")
                ui.number(
                    value=row["value"],
                    min=0,
                    step=30,
                    on_change=lambda e, i=idx: state["inputs"][i].__setitem__(
                        "value", float(e.value or 0)
                    ),
                ).classes("w-20").props("dense outlined")
                ui.button(
                    icon="close", on_click=lambda _, i=idx: on_remove_input_row(i)
                ).props("flat dense round size=xs color=grey")