"""Extraction (plans/block_diagram.md §4, phase 1): a module, an HwSystem and a Simulation become one
graph format; roles separate DUT, testbench and environment; composite links keep their parts."""

from __future__ import annotations

import pytest

from waveflow.simulation.simulation import Simulation
from waveflow.viz import (
    Graph,
    from_module,
    from_simulation,
    from_system,
    outline,
    to_graph,
    view,
)


def _ends(v):
    return sorted((e.src.child, e.src.port, e.dst.child, e.dst.port) for e in v.edges)


# -- a composite kernel alone ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def ring():
    from examples.ring_stub.ring_stub import RingStub

    return from_module(RingStub(sim=Simulation()))


def test_ring_stub_children_and_links(ring):
    root = ring.root
    assert [c.name for c in root.children] == ["mux", "k", "post"], outline(ring)
    assert all(c.kind == "kernel" and c.role == "dut" for c in root.children)
    assert _ends(view(ring)) == sorted([
        ("mux", "m_k", "k", "s_in"),
        ("mux", "m_tag", "post", "s_tag"),
        ("k", "m_out", "post", "s_k"),
        ("post", "m_fb", "mux", "s_fb"),          # the feedback loop
        ("post", "m_crd", "mux", "s_crd"),        # the credits
    ]), outline(ring)
    assert all(e.edge.kind == "stream" for e in view(ring).edges)


def test_ring_stub_boundary_maps_to_children(ring):
    rid = ring.root.id
    assert ring.root.attrs["boundary"] == {"s_in": f"{rid}/mux/s_in", "m_out": f"{rid}/post/m_out",
                                           "m_status": f"{rid}/post/m_status"}


def test_ports_carry_direction(ring):
    mux = ring.root.child("mux")
    assert mux.port("s_in").direction == "in" and mux.port("m_k").direction == "out"


def test_json_round_trips(ring):
    again = Graph.from_json(ring.to_json())
    assert again.to_dict() == ring.to_dict()


# -- a system: the DUT in its testbench ------------------------------------------------------------------


def test_harness_puts_the_dut_in_a_group_and_the_stand_ins_outside():
    from examples.ring_stub.ring_stub import RingStub
    from waveflow.hw.harness import harness

    g = from_system(harness(RingStub, workload="test"))
    roles = {c.name: (c.kind, c.role) for c in g.root.children}
    assert roles == {"ring_stub": ("kernel", "dut"), "s_in_driver": ("driver", "testbench"),
                     "m_out_sink": ("sink", "testbench"), "m_status_sink": ("sink", "testbench")}
    assert [gr.members for gr in g.groups] == [["system/ring_stub"]]
    # A wire into the composite takes the composite's boundary name, from either side of it.
    assert _ends(view(g)) == sorted([("s_in_driver", "stream_ep", "ring_stub", "s_in"),
                                     ("ring_stub", "m_out", "m_out_sink", "stream_ep"),
                                     ("ring_stub", "m_status", "m_status_sink", "stream_ep")])
    inside = view(g, "system/ring_stub")
    assert len(inside.edges) == 5 + 3
    assert sorted(inside.boundary_ports()) == ["m_out", "m_status", "s_in"]


def test_bus_system_has_a_crossbar_hub_and_a_host():
    from examples.stream_kernel.stream_kernel_mm import mm_system

    g = to_graph(mm_system())
    assert g.source == "system" and g.unregistered == []
    dut = g.root.child("poly_mm_dut")
    assert dut.role == "dut" and dut.kind == "dut_top"
    xbar = dut.child("xbar")
    assert xbar.kind == "crossbar" and xbar.attrs["hub"] and xbar.role == "dut"
    assert {p.name for p in xbar.ports} == {"master_0", "slave_0", "slave_1", "slave_2"}
    assert g.root.child("host").kind == "host" and g.root.child("host").role == "testbench"
    top = _ends(view(g))
    assert ("host", "m", "poly_mm_dut", "xbar/master_0") in top, outline(g)
    assert sum(1 for e in view(g).edges if e.edge.kind == "irq") == 3


def test_credit_stream_is_one_edge_with_its_parts():
    from examples.markov.markov import default_jobs, markov_system

    g = to_graph(markov_system(default_jobs(), link="direct"))
    dut = g.root.child("markov_dut")
    (u,) = [e for e in dut.edges if e.name == "u"]
    assert u.kind == "credit" and len(u.parts) == 2, outline(g)
    assert u.src.endswith("gen/m_u") and u.dst.endswith("chain/core/s_u")
    # The physical streams are not drawn a second time on their own.
    assert not any(e.edge.attrs.get("class") == "StreamIF" and e.edge is not u
                   for e in view(g, dut.id).edges if e.edge.src == u.src)


# -- the environment: a testbench graph with an RF channel ----------------------------------------------


def test_rf_testbench_roles_and_links():
    from examples.rt_sounder.rt_sounder import RtSounderTB

    g = from_module(RtSounderTB(name="tb", sim=Simulation()))
    roles = {c.name: (c.kind, c.role) for c in g.root.children}
    assert roles == {"rfdc": ("rf_adaptor", "dut"), "chan": ("rf_channel", "environment"),
                     "drv": ("driver", "testbench"), "snk": ("sink", "testbench")}, outline(g)
    assert g.root.role == "other"     # a testbench composite: which kernel is the DUT is not said
    assert sorted(e.edge.kind for e in view(g).edges) == ["rf_samples", "rf_samples", "stream", "stream"]
    assert ("rfdc", "tx_rf", "chan", "rf_in") in _ends(view(g))
    assert g.unregistered == []


def test_simulation_draws_every_root():
    from examples.markov.markov import default_jobs, markov_system

    s = markov_system(default_jobs(), link="mm")
    g = from_simulation(s.sim)
    assert g.source == "simulation"
    assert {c.name for c in g.root.children} >= {"host", "markov_dut"}
    assert g.root.child("markov_dut").role == "dut" and g.root.child("host").role == "testbench"


def test_an_unregistered_class_is_drawn_generic_and_listed():
    from waveflow.hw.hw_module import HwModule

    class GoldenProbe(HwModule):
        pass

    g = from_module(GoldenProbe(name="probe", sim=Simulation()))
    assert g.root.kind == "module"
    assert any(u.endswith("GoldenProbe") for u in g.unregistered)


def test_cli_writes_json(tmp_path, monkeypatch):
    from waveflow.cli import main

    out = tmp_path / "g.json"
    assert main(["diagram", "examples.ring_stub.ring_stub:RingStub", "-o", str(out), "--text"]) == 0
    g = Graph.from_json(out.read_text())
    assert [c.name for c in g.root.children] == ["mux", "k", "post"]
    assert main(["diagram", "examples.ring_stub.ring_stub:Nope", "--text"]) == 1
