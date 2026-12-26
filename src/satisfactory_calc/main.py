from __future__ import annotations

import multiprocessing

from nicegui import native, ui

# Enregistre la page @ui.page("/") auprès de NiceGUI
import satisfactory_calc.ui  # noqa: F401


def main() -> None:
    multiprocessing.freeze_support()
    ui.run(
        title="Satisfactory Production Optimizer",
        dark=True,
        reload=False,
        native=False,
        show=True,
        port=native.find_open_port(),
    )


if __name__ == "__main__":
    main()