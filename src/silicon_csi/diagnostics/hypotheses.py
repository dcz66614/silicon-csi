"""H0 plus the four fault families, category-balanced priors, and the simulation budget.

Blueprint 8.1 fixes the candidate grid. Blueprint 8.2 splits the prior so a
family with more parameter combinations does not dominate before any data is
seen. Candidates past ``max_simulations`` are not claimed as a full search.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from silicon_csi.cases.schema import (
    MASK_SHIFT_VALUES,
    OVERETCH_EXTRA_DEPTHS,
    UNDERDEPOSIT_DELTAS,
    DepositStep,
    EtchStep,
    FaultSpec,
    PatternStep,
    Recipe,
)

H0_FAMILY = "H0"
FAULT_FAMILIES = ("MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK")
H0_PRIOR = 0.10
N_FAULT_FAMILIES = 4
DEFAULT_MAX_SIMULATIONS = 300

# Blueprint 8.1. Coarser than the generator, which may draw any width in 2..7.
PARTICLE_BLOCK_WIDTHS = (2, 4, 6)

_MASK_SHIFT_DELTAS = tuple(sorted(MASK_SHIFT_VALUES))
_OVERETCH_DEPTHS = tuple(sorted(OVERETCH_EXTRA_DEPTHS))
_UNDERDEPOSIT_DELTAS = tuple(sorted(UNDERDEPOSIT_DELTAS))


@dataclass(frozen=True)
class Hypothesis:
    """One explanation. ``fault is None`` is the no-fault hypothesis H0."""

    fault: FaultSpec | None

    @property
    def family(self) -> str:
        if self.fault is None:
            return H0_FAMILY
        return self.fault.fault_type


@dataclass(frozen=True)
class HypothesisSpace:
    """Hypotheses that will be simulated, with one prior each."""

    hypotheses: tuple[Hypothesis, ...]
    priors: tuple[float, ...]
    search_truncated: bool
    enumerated_count: int

    def __post_init__(self) -> None:
        if len(self.hypotheses) != len(self.priors):
            raise ValueError("each hypothesis needs exactly one prior")
        if self.enumerated_count < len(self.hypotheses):
            raise ValueError("enumerated_count cannot be smaller than the returned list")
        if any(prior <= 0.0 or prior != prior for prior in self.priors):
            raise ValueError("priors must be finite and positive")


def category_priors(hypotheses: Sequence[Hypothesis]) -> tuple[float, ...]:
    """Return P(H0)=0.10, with 0.90 split across the four families and then each family.

    A family that is absent from ``hypotheses`` keeps its share unallocated.
    The posterior normalises over the hypotheses that are actually present.
    """

    counts = Counter(hypothesis.family for hypothesis in hypotheses)
    family_mass = (1.0 - H0_PRIOR) / N_FAULT_FAMILIES
    priors: list[float] = []
    for hypothesis in hypotheses:
        if hypothesis.family == H0_FAMILY:
            priors.append(H0_PRIOR / counts[H0_FAMILY])
        else:
            priors.append(family_mass / counts[hypothesis.family])
    return tuple(priors)


def enumerate_hypotheses(
    recipe: Recipe,
    *,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
) -> HypothesisSpace:
    """Enumerate legal H0 and fault candidates, then apply the simulation budget."""

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    limit = _non_negative_int(max_simulations, "max_simulations")

    groups = _legal_groups(recipe)
    enumerated_count = sum(len(group) for group in groups.values())
    selected, truncated = _apply_budget(groups, limit)
    return HypothesisSpace(
        hypotheses=tuple(selected),
        priors=category_priors(selected),
        search_truncated=truncated,
        enumerated_count=enumerated_count,
    )


def _legal_groups(recipe: Recipe) -> dict[str, list[Hypothesis]]:
    groups: dict[str, list[Hypothesis]] = {H0_FAMILY: [Hypothesis(None)]}
    groups["MASK_SHIFT"] = _mask_shifts(recipe)
    groups["OVERETCH"] = _overetches(recipe)
    groups["UNDERDEPOSIT"] = _underdeposits(recipe)
    groups["PARTICLE_BLOCK"] = _particle_blocks(recipe)
    return groups


def _mask_shifts(recipe: Recipe) -> list[Hypothesis]:
    width = recipe.simulation.width
    hypotheses: list[Hypothesis] = []
    for step in recipe.steps:
        if not isinstance(step, PatternStep):
            continue
        for delta in _MASK_SHIFT_DELTAS:
            if _shift_in_bounds(step, delta, width):
                hypotheses.append(_fault(step.id, "MASK_SHIFT", {"mask_shift": delta}))
    return hypotheses


def _overetches(recipe: Recipe) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    for step in recipe.steps:
        if isinstance(step, EtchStep):
            for depth in _OVERETCH_DEPTHS:
                hypotheses.append(_fault(step.id, "OVERETCH", {"extra_depth": depth}))
    return hypotheses


def _underdeposits(recipe: Recipe) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    for step in recipe.steps:
        if not isinstance(step, DepositStep) or step.material != "METAL":
            continue
        for delta in _UNDERDEPOSIT_DELTAS:
            if step.thickness - delta < 1:
                continue
            hypotheses.append(_fault(step.id, "UNDERDEPOSIT", {"delta": delta}))
    return hypotheses


def _particle_blocks(recipe: Recipe) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    seen: set[tuple[str, int, int]] = set()
    for step in recipe.steps:
        if not isinstance(step, EtchStep):
            continue
        for start, end in _openings_before(recipe, step):
            for width in PARTICLE_BLOCK_WIDTHS:
                if end - start < width:
                    continue
                for x_start in range(start, end - width + 1):
                    x_end = x_start + width
                    key = (step.id, x_start, x_end)
                    if key in seen:
                        continue
                    seen.add(key)
                    hypotheses.append(
                        _fault(step.id, "PARTICLE_BLOCK", {"x_start": x_start, "x_end": x_end})
                    )
    return hypotheses


def _openings_before(recipe: Recipe, etch: EtchStep) -> tuple[tuple[int, int], ...]:
    """Nominal PATTERN openings that a particle on this etch step can block."""

    etch_index = recipe.steps.index(etch)
    patterns = [step for step in recipe.steps[:etch_index] if isinstance(step, PatternStep)]
    if not patterns:
        return ()
    pattern = patterns[-1]
    return tuple(
        (start + pattern.mask_shift, end + pattern.mask_shift)
        for start, end in pattern.open_intervals
    )


def _shift_in_bounds(step: PatternStep, delta: int, width: int) -> bool:
    for start, end in step.open_intervals:
        shifted_start = start + delta
        shifted_end = end + delta
        if shifted_start < 0 or shifted_end > width or shifted_end <= shifted_start:
            return False
    return True


def _fault(step_id: str, fault_type: str, parameters: dict[str, int]) -> Hypothesis:
    return Hypothesis(FaultSpec(step_id=step_id, fault_type=fault_type, parameters=parameters))


def _apply_budget(
    groups: dict[str, list[Hypothesis]],
    max_simulations: int,
) -> tuple[list[Hypothesis], bool]:
    order = (H0_FAMILY, *FAULT_FAMILIES)
    full = [hypothesis for family in order for hypothesis in groups[family]]
    if len(full) <= max_simulations:
        return full, False

    # The particle grid is the one blueprint 8.1 tells us to coarsen. Other
    # families stay intact until they themselves exceed the budget.
    fixed = [
        hypothesis
        for family in (H0_FAMILY, "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT")
        for hypothesis in groups[family]
    ]
    if len(fixed) >= max_simulations:
        return fixed[:max_simulations], True
    particle_slots = max_simulations - len(fixed)
    return fixed + _coarse_sample(groups["PARTICLE_BLOCK"], particle_slots), True


def _coarse_sample(hypotheses: list[Hypothesis], count: int) -> list[Hypothesis]:
    """Keep ``count`` candidates spread across the predetermined particle grid."""

    if count <= 0 or not hypotheses:
        return []
    if count >= len(hypotheses):
        return list(hypotheses)
    if count == 1:
        return [hypotheses[len(hypotheses) // 2]]

    last = len(hypotheses) - 1
    chosen: list[Hypothesis] = []
    seen: set[int] = set()
    for slot in range(count):
        index = (slot * last + (count - 1) // 2) // (count - 1)
        if index not in seen:
            seen.add(index)
            chosen.append(hypotheses[index])
    if len(chosen) < count:
        for index, hypothesis in enumerate(hypotheses):
            if index not in seen:
                chosen.append(hypothesis)
                if len(chosen) == count:
                    break
    return chosen


def _non_negative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value
