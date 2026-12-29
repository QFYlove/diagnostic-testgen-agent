"""Offline differential-execution diagnosis prototype for surviving mutants.

This package is a standalone prototype. It is NOT wired into ``AgentRunner``,
prompts or conditions, and it does not touch the B0/B1/M0/M1 pipeline.
"""

from __future__ import annotations

EVIDENCE_SCHEMA = "diag-evidence/1"
DIAGNOSIS_SCHEMA = "diag-diagnosis/1"
FIXTURE_SCHEMA = "diag-fixture/1"

__all__ = ["EVIDENCE_SCHEMA", "DIAGNOSIS_SCHEMA", "FIXTURE_SCHEMA"]
