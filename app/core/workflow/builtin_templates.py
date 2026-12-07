"""Built-in demo workflow templates for the Automation page.

Each template is a definition dict in the same format as
automation_definitions.definition ({"name", "steps": [...]}), so it runs
through the same engine path as a saved workflow.

They are deliberately side-effect free: only `delay`, `noop` and `approval`
steps — no email, no AI calls, no external requests.  Their job is to show
what each orchestration pattern does (order, parallelism, a human gate,
compensation) on real engine runs.
"""
from __future__ import annotations

import copy

BUILTIN_TEMPLATES: dict[str, dict] = {
    "sequential": {
        "name": "Sequential pipeline",
        "steps": [
            {"id": "fetch",   "name": "Fetch",   "kind": "delay", "args": {"seconds": 1}},
            {"id": "process", "name": "Process", "kind": "delay", "args": {"seconds": 1},
             "depends_on": ["fetch"]},
            {"id": "store",   "name": "Store",   "kind": "noop", "depends_on": ["process"]},
        ],
    },
    "parallel": {
        "name": "Parallel fan-out",
        "steps": [
            {"id": "branch_a", "name": "Branch A", "kind": "delay", "args": {"seconds": 2}},
            {"id": "branch_b", "name": "Branch B", "kind": "delay", "args": {"seconds": 2}},
            {"id": "branch_c", "name": "Branch C", "kind": "delay", "args": {"seconds": 2}},
            {"id": "merge",    "name": "Merge results", "kind": "noop",
             "depends_on": ["branch_a", "branch_b", "branch_c"]},
        ],
    },
    "approval": {
        "name": "Human-in-the-loop",
        "steps": [
            {"id": "prepare", "name": "Prepare", "kind": "delay", "args": {"seconds": 1}},
            {"id": "review",  "name": "Manual review", "kind": "approval",
             "requires_approval": True, "depends_on": ["prepare"]},
            {"id": "publish", "name": "Publish", "kind": "noop", "depends_on": ["review"]},
        ],
    },
    "saga": {
        "name": "Saga (compensating)",
        "steps": [
            {"id": "reserve", "name": "Reserve stock",  "kind": "delay", "args": {"seconds": 1},
             "compensate": True},
            {"id": "charge",  "name": "Charge payment", "kind": "delay", "args": {"seconds": 1},
             "compensate": True, "depends_on": ["reserve"]},
            {"id": "confirm", "name": "Confirm order",  "kind": "noop", "depends_on": ["charge"]},
        ],
    },
}


def get_builtin_template(kind: str) -> dict | None:
    """Return a deep copy of the template definition, or None if unknown."""
    tpl = BUILTIN_TEMPLATES.get(kind)
    return copy.deepcopy(tpl) if tpl is not None else None
