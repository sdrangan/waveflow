"""waveflow.viz -- block diagrams of Waveflow designs (``plans/block_diagram.md``).

One graph format (:mod:`waveflow.viz.graph`) with several producers -- a built module, an
``HwSystem`` or a whole ``Simulation`` (:mod:`waveflow.viz.extract`), or an agent's sketch of an
architecture not yet built (:mod:`waveflow.viz.sketch`) -- and a kind registry
(:mod:`waveflow.viz.kinds`) through which new blocks, testbench objects and links are drawn without
changing the core.  :mod:`waveflow.viz.diff` compares a sketch with what was built.  The guide page is ``docs/guide/ai_tooling/diagrams.md``.
"""

from waveflow.viz.diff import GraphDiff, diff_graphs
from waveflow.viz.extract import from_module, from_simulation, from_system, to_graph
from waveflow.viz.graph import Edge, Graph, Group, Node, Port, outline, view
from waveflow.viz.kinds import (
    EdgeKind,
    NodeKind,
    edge_kind_of,
    edge_kinds,
    node_kind_of,
    node_kinds,
    register_edge_kind,
    register_node_kind,
)
from waveflow.viz.sketch import SketchError, from_sketch, load_sketch

__all__ = [
    "Edge", "EdgeKind", "Graph", "GraphDiff", "Group", "Node", "NodeKind", "Port", "SketchError",
    "diff_graphs", "edge_kind_of", "edge_kinds", "from_module", "from_simulation", "from_sketch", "from_system",
    "load_sketch", "node_kind_of", "node_kinds", "outline", "register_edge_kind",
    "register_node_kind", "to_graph", "view",
]
