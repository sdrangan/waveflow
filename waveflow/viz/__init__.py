"""waveflow.viz -- block diagrams of Waveflow designs (``plans/block_diagram.md``).

One graph format (:mod:`waveflow.viz.graph`) with several producers -- a built module, an
``HwSystem`` or a whole ``Simulation`` (:mod:`waveflow.viz.extract`), and later an agent's sketch --
and a kind registry (:mod:`waveflow.viz.kinds`) through which new blocks, testbench objects and links
are drawn without changing the core.
"""

from waveflow.viz.extract import from_module, from_simulation, from_system, to_graph
from waveflow.viz.graph import Edge, Graph, Group, Node, Port, outline, view
from waveflow.viz.kinds import (
                                EdgeKind,
                                NodeKind,
                                edge_kind_of,
                                node_kind_of,
                                register_edge_kind,
                                register_node_kind,
)

__all__ = [
    "Edge", "EdgeKind", "Graph", "Group", "Node", "NodeKind", "Port",
    "edge_kind_of", "from_module", "from_simulation", "from_system", "node_kind_of", "outline",
    "register_edge_kind", "register_node_kind", "to_graph", "view",
]
