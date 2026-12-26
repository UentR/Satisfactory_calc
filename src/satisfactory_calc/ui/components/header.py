from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from nicegui import ui


@dataclass
class HeaderWidgets:
    save_name_input: ui.input
    save_select: ui.select


def build_header(
    saves_options: dict[str, str],
    on_save: Callable[[], None],
    on_load: Callable[[], None],
    on_delete_save: Callable[[], None],
    on_select_save: Callable[[str | None], None],
    on_calculate: Callable[[], None],
    on_quit: Callable[[], None],
) -> HeaderWidgets:
    with ui.header().classes(
        "bg-[#181818] border-b border-[#383838] items-center justify-between px-4 py-2 gap-2 flex-wrap"
    ):
        with ui.row().classes("items-center gap-3"):
            ui.icon("precision_manufacturing", color="#fa9549", size="md")
            ui.label("Satisfactory Production Optimizer").classes("text-lg font-bold tracking-wide")

        with ui.row().classes("items-center gap-2"):
            save_name_input = ui.input(placeholder="Nom du plan...").props(
                "dense outlined dark"
            ).classes("w-44")
            ui.button("Sauvegarder", icon="save", on_click=on_save).props(
                "dense unelevated color=green-8"
            )
            save_select = ui.select(
                options=saves_options,
                label="Charger",
                on_change=lambda e: on_select_save(e.value),
            ).props("dense outlined dark clearable").classes("w-56")
            ui.button(icon="folder_open", on_click=on_load).props(
                "flat dense round color=orange"
            ).tooltip("Charger la sauvegarde sélectionnée")
            ui.button(icon="delete", on_click=on_delete_save).props(
                "flat dense round color=red-4"
            ).tooltip("Supprimer la sauvegarde sélectionnée")
            ui.separator().props("vertical")
            ui.button("Calculer", icon="play_arrow", on_click=on_calculate).props(
                "color=orange-8 unelevated"
            )
            ui.button("Quitter", icon="power_settings_new", on_click=on_quit).props(
                "flat dense color=red-4"
            ).tooltip("Ferme l'application en arrière-plan")

    return HeaderWidgets(
        save_name_input=save_name_input,
        save_select=save_select,
    )