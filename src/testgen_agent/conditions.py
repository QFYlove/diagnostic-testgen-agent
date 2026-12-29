"""Experimental conditions and their fixed feedback semantics.

The four conditions are fixed by the experiment design:

* ``B0`` - original tests only; no LLM call.
* ``B1`` - agent feedback = test execution results + coverage only.
* ``M0`` - B1 plus surviving mutants (id, file, line, operator, description,
  diff summary).
* ``M1`` - M0 plus a per-survivor coverage label
  (``UNCOVERED`` | ``EXECUTED_NOT_DETECTED`` | ``UNKNOWN``).

Apart from the condition-specific feedback content, B1/M0/M1 share the same
model, prompt skeleton, budgets, iteration limit and termination rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Condition(str, Enum):
    """The four experimental conditions."""

    B0 = "B0"
    B1 = "B1"
    M0 = "M0"
    M1 = "M1"


def parse_condition(value: "str | Condition") -> Condition:
    """Parse a condition name into :class:`Condition`.

    Accepts a :class:`Condition` or a string (case-insensitive, surrounding
    whitespace ignored). Raises ``ValueError`` for unknown values.
    """
    if isinstance(value, Condition):
        return value
    if not isinstance(value, str):
        raise ValueError(f"unknown condition: {value!r}")
    key = value.strip().upper()
    try:
        return Condition(key)
    except ValueError:
        known = ", ".join(c.value for c in Condition)
        raise ValueError(f"unknown condition: {value!r} (expected one of: {known})") from None


@dataclass(frozen=True)
class ConditionSpec:
    """Static description of what a condition shows to the agent."""

    condition: Condition
    uses_llm: bool
    shows_coverage: bool
    shows_mutants: bool
    shows_labels: bool
    has_mutation_tools: bool
    description: str


CONDITION_SPECS: dict[Condition, ConditionSpec] = {
    Condition.B0: ConditionSpec(
        condition=Condition.B0,
        uses_llm=False,
        shows_coverage=False,
        shows_mutants=False,
        shows_labels=False,
        has_mutation_tools=False,
        description="Baseline: run the original tests only; no LLM call.",
    ),
    Condition.B1: ConditionSpec(
        condition=Condition.B1,
        uses_llm=True,
        shows_coverage=True,
        shows_mutants=False,
        shows_labels=False,
        has_mutation_tools=False,
        description=(
            "Agent feedback = test execution results + coverage only; "
            "no mutation information and no mutation tools."
        ),
    ),
    Condition.M0: ConditionSpec(
        condition=Condition.M0,
        uses_llm=True,
        shows_coverage=True,
        shows_mutants=True,
        shows_labels=False,
        has_mutation_tools=True,
        description=(
            "B1 + surviving mutants (id, file, line, operator, description, "
            "diff summary); mutation tools list_survivors and show_mutant."
        ),
    ),
    Condition.M1: ConditionSpec(
        condition=Condition.M1,
        uses_llm=True,
        shows_coverage=True,
        shows_mutants=True,
        shows_labels=True,
        has_mutation_tools=True,
        description=(
            "M0 + per-survivor coverage label (UNCOVERED | "
            "EXECUTED_NOT_DETECTED | UNKNOWN). EXECUTED_NOT_DETECTED is an "
            "observation only: the line was executed but the mutant was not "
            "detected; it does not by itself show that assertions are weak "
            "(the defect may not propagate to an observable output, or the "
            "mutant may be equivalent)."
        ),
    ),
}


__all__ = ["Condition", "ConditionSpec", "CONDITION_SPECS", "parse_condition"]
