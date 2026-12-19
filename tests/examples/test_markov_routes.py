"""markov synthesized both ways (``plans/ip_packaging_routes.md`` Stage 6): the record the docs quote,
``docs/examples/markov/images/routes.json``, and the measurement that produces it.

**The record** (default tests, no tools): its claims hold -- the linked total is the parts plus the
measured link term, and the per-device route costs well under 1% LUT against the global one.

**The measurement** (opt-in, ``-m vivado`` or this file selected; Vivado and markov's csynth'd kernels):
a fresh run of ``markov_routes`` reproduces the record's area exactly.  It synthesizes the design both
ways, minutes cold, so it is not an ``-m xsi`` gate: re-measure when the routes or the packaging change
(``python -m examples.markov.markov_build --through sync_routes_figure``).  The record's seconds are not
compared: a run's seconds measure the machine as much as the design.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from examples.markov.markov_build import HERE, WORKSPACE, build_dag
from examples.markov.markov_routes import COUNTERS, DOCS, PARTS, RESULTS
from tests.examples._system_run import WORK, system_run

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record() -> dict:
    return json.loads((REPO / DOCS[0]).read_text(encoding="utf-8"))


def test_the_linked_total_is_the_parts_plus_the_link_term(record):
    pd = record["per_device"]
    for k in COUNTERS:
        assert pd["linked"][k] == (sum(pd["parts"][p][k] for p in PARTS) + pd["top"][k]
                                   + pd["link_term"][k]), k


def test_per_device_costs_under_one_percent_of_area(record):
    assert abs(record["gap_pct"]["lut"]) < 1.0 and abs(record["gap_pct"]["ff"]) < 1.0
    assert record["gap"]["bram"] == 0


@pytest.mark.vivado
def test_a_fresh_run_reproduces_the_documented_area(request, record):
    """The measurement, opt-in: it synthesizes markov both ways."""
    if "test_markov_routes.py" not in " ".join(map(str, request.config.args)) and \
            "vivado" not in request.config.option.markexpr:
        pytest.skip("a measurement, opt-in: select this file or -m vivado")
    system_run(build_dag(work_dir=WORK), HERE, WORKSPACE, through="markov_routes")
    fresh = json.loads((HERE / RESULTS[0]).read_text(encoding="utf-8"))
    for key in ("part", "period_ns", "global", "per_device", "gap"):
        assert fresh[key] == record[key], (
            f"routes.json's {key} moved: re-run --through sync_routes_figure and update synth.md")
