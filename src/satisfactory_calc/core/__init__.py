from __future__ import annotations

from satisfactory_calc.core.activities import build_activities
from satisfactory_calc.core.cleanup import cleanup_solution
from satisfactory_calc.core.constants import (
    DEFAULT_UNLIMITED_INPUTS,
    MAP_RESOURCES_LIMITS,
    SAVES_DIR,
    get_clean_data_dir,
    get_saves_dir,
    MAP_MAX_SOMERSLOOPS,
    get_machine_somersloop_slots,
    get_machine_power_spec,
    split_machine_clocks,
    estimate_step_power_mw,
)
from satisfactory_calc.core.data_loader import (
    get_item_unit,
    get_machine_name,
    get_non_sinkable_waste_items,
    load_game_data,
    get_fluid_items,
)
from satisfactory_calc.core.lp_builder import (
    build_lp_structure,
    extract_result,
    solve_quantized_milp,
)
from satisfactory_calc.core.persistence import (
    delete_project,
    deserialize_result,
    list_saves,
    load_project,
    save_project,
    serialize_result,
)
from satisfactory_calc.core.planner import (
    build_plan,
    compute_step_depths,
    simplify_plan,
)
from satisfactory_calc.core.solver import (
    solve_maximize,
    solve_maximize_rounded,
    solve_target,
)
from satisfactory_calc.core.types import (
    GameData,
    OptimizationResult,
    RecipeFilter,
)

__all__ = [
    # constants
    "DEFAULT_UNLIMITED_INPUTS",
    "MAP_RESOURCES_LIMITS",
    "SAVES_DIR",
    "get_clean_data_dir",
    "get_saves_dir",
    "MAP_MAX_SOMERSLOOPS",
    "get_machine_somersloop_slots",
    "get_machine_power_spec",
    "split_machine_clocks",
    "estimate_step_power_mw",
    # types
    "GameData",
    "OptimizationResult",
    "RecipeFilter",
    # data_loader
    "get_item_unit",
    "get_machine_name",
    "get_non_sinkable_waste_items",
    "load_game_data",
    "get_fluid_items",
    # activities
    "build_activities",
    # lp_builder
    "build_lp_structure",
    "extract_result",
    "solve_quantized_milp",
    # cleanup
    "cleanup_solution",
    # solver
    "solve_maximize",
    "solve_maximize_rounded",
    "solve_target",
    # planner
    "build_plan",
    "compute_step_depths",
    "simplify_plan",
    # persistence
    "delete_project",
    "deserialize_result",
    "list_saves",
    "load_project",
    "save_project",
    "serialize_result",
]