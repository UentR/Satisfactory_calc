from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class GameData:
    recipes_standard: dict[str, dict]
    recipes_alternate: dict[str, dict]
    recipes_packaging: dict[str, dict]
    items: dict[str, dict]
    fuels: dict[str, dict]
    generators: dict[str, dict]
    machines: dict[str, dict]
    raw_resources: set[str]


@dataclass
class RecipeFilter:
    allow_alternates: bool = False
    allowed_alternates: set[str] | None = None
    allow_packaging: bool = False
    allow_converter: bool = True
    no_nuclear_waste: bool = False
    balance_fluids: bool = True
    allow_fluid_packaging_sink: bool = True
    excluded_machines: set[str] = field(default_factory=set)
    excluded_recipes: set[str] = field(default_factory=set)
    allowed_generators: set[str] | None = None
    max_somersloops: int = 0
    sloop_max_clock: float = 2.5


@dataclass
class OptimizationResult:
    success: bool
    status: str
    objective_value: float | None
    recipe_rates: dict[str, float]
    generator_rates: dict[str, float]
    inputs_used: dict[str, float]
    outputs_produced: dict[str, float]
    power_produced_mw: float
    total_machines: float
    sink_points_per_min: float
    activities_used: list[dict] = field(default_factory=list)
    input_overflow: dict[str, float] = field(default_factory=dict)
    somersloops_used: int = 0
    sloop_machines: dict[str, int] = field(default_factory=dict)