"""kinds_builtin.py -- the kinds Waveflow itself defines, registered on import of the registry.

Every class is named by its dotted path, so nothing here imports the subsystem it describes (``rfenv``,
``cpu``, ``linalg`` stay unloaded until a design uses them).  ``tests/viz/test_kinds.py`` imports each
path, so a renamed class fails a test rather than silently falling back to a generic box.

The roles are **defaults**: a source that knows better overrides them (``HwSystem`` puts a memory model
in the testbench, and everything under the DUT in the DUT).
"""

from __future__ import annotations

from waveflow.viz.kinds import (
    EdgeKind,
    NodeKind,
    register_edge_kind,
    register_node_kind,
)


def _attrs(*names: str):
    """A hover that reads the named attributes the object has (skipping absent or ``None`` ones)."""

    def hover(obj) -> dict:
        out = {}
        for n in names:
            v = getattr(obj, n, None)
            if v is not None:
                out[n] = v
        return out

    return hover


# -- nodes: the fallbacks first (a generic box, listed as unregistered) ------------------------------

register_node_kind(NodeKind(
    name="sim_object", match="waveflow.simulation.simobj.SimObj", fallback=True,
    style={"shape": "box"}, description="Any simulation participant no other kind covers."))
register_node_kind(NodeKind(
    name="module", match="waveflow.hw.hw_module.HwModule", fallback=True,
    style={"shape": "box"}, description="A hardware module no other kind covers."))

# -- the DUT's parts ----------------------------------------------------------------------------------

register_node_kind(NodeKind(
    name="kernel", match="waveflow.hw.hw_freerun.FreeRunMod",
    style={"shape": "box"},
    description="A kernel: a FreeRunMod on streams, a leaf or a composite of child kernels."))
register_node_kind(NodeKind(
    name="host_kernel", match="waveflow.hw.hw_hostactivated.HostActivated", role="dut",
    style={"shape": "box"}, description="A host-launched kernel."))
register_node_kind(NodeKind(
    name="library_kernel", library=True, role="dut",
    match=("waveflow.dsp.ssr_fft.hw.SsrFft",
           "waveflow.linalg.systolic_engine.SystolicEngine",
           "waveflow.linalg.systolic_engine_mem.SystolicEngineMem",
           "waveflow.vecunit.unit.VecUnit",
           "waveflow.dsp.nco.hw.SinCos",
           "waveflow.dsp.nco.hw.Nco"),
    style={"shape": "box", "badge": "lib"},
    hover=_attrs("L", "R", "direction"),
    description="A library kernel that is hard to build well: an FFT, a systolic engine, the vector unit, "
                "the NCO and CORDIC."))
register_node_kind(NodeKind(
    name="stream_block", library=True, role="dut",
    match=("waveflow.streams.broadcast.StreamBroadcast",
           "waveflow.streams.arbiter.StreamArbiter",
           "waveflow.streams.demux.StreamDemux",
           "waveflow.streams.dispatch.StreamDispatch",
           "waveflow.streams.framer.StreamFramer",
           "waveflow.streams.passthru.StreamPass"),
    style={"shape": "small"},
    description="A library stream block: broadcast, arbiter, demux, dispatch, framer, pass."))
register_node_kind(NodeKind(
    name="mem_adaptor", library=True, role="dut",
    match=("waveflow.hw.mem_stream.MemRStream", "waveflow.hw.mem_stream.MemWStream"),
    style={"shape": "adaptor"},
    description="A memory adaptor: streams on one side, AXI-MM to a memory on the other."))
register_node_kind(NodeKind(
    name="host_view", library=True, role="dut",
    match=("waveflow.hw.mm_queue.MemSlaveWStream", "waveflow.hw.mm_queue.MemSlaveRStream",
           "waveflow.hw.mm_regbank.MemSlaveRegBank", "waveflow.hw.mm_credit.MemSlaveCreditIn",
           "waveflow.hw.mm_bram.MemSlaveBramWindow", "waveflow.hw.mm_adaptor.MemSlaveAdaptor",
           "waveflow.hw.mm_credit.MmStreamWriter"),
    style={"shape": "adaptor"},
    description="A host-facing adaptor: a queue, register bank, credit or BRAM window on the bus."))
register_node_kind(NodeKind(
    name="rf_adaptor", library=True, role="dut",
    match=("waveflow.hw.rfdc.Rfdc",
           "waveflow.hw.rf_samp_buf.RfSampBufRx", "waveflow.hw.rf_samp_buf_tx.RfSampBufTx",
           "waveflow.hw.rf_shot_rx.RfShotRx", "waveflow.hw.rf_shot_tx.RfShotTx",
           "waveflow.hw.rf_tx_stream.RfTxStream", "waveflow.hw.rf_relayout.RfRelayout"),
    style={"shape": "adaptor"},
    description="An RF adaptor: the converters (Rfdc) and the sample buffers beside them."))
register_node_kind(NodeKind(
    name="device", match="waveflow.hw.mm_device.MmSlaveDevice", role="dut",
    style={"shape": "container"},
    description="A device: one kernel with its host-facing adaptors; one IP."))
register_node_kind(NodeKind(
    name="dut_top", match="waveflow.hw.hw_system.DutTop", role="dut",
    style={"shape": "container"},
    description="The DUT's root: devices, memories and the interconnect."))
register_node_kind(NodeKind(
    name="memory", library=True, match="waveflow.hw.memory.MemoryMod", role="dut",
    style={"shape": "memory"},
    hover=_attrs("size"),
    description="A memory (on chip, or a DDR model)."))

# -- the testbench ------------------------------------------------------------------------------------

register_node_kind(NodeKind(
    name="driver", match="waveflow.simulation.stream_tb.StreamDriver", role="testbench",
    style={"shape": "terminal"}, hover=_attrs("in_bundle", "bitwidth"),
    description="A stream driver: plays a recorded bundle into a port."))
register_node_kind(NodeKind(
    name="sink", match="waveflow.simulation.stream_tb.StreamSink", role="testbench",
    style={"shape": "terminal"}, hover=_attrs("out_bundle", "bitwidth"),
    description="A stream sink: records what a port sends."))
register_node_kind(NodeKind(
    name="host", match="waveflow.sw.threads.SwHost", role="testbench",
    style={"shape": "host"},
    description="A host program on the bus, with a C++ twin for RTL."))
register_node_kind(NodeKind(
    name="rf_tb", role="testbench",
    match=("waveflow.simulation.rf_tb.RfDataSource", "waveflow.simulation.rf_tb.RfDataSink"),
    style={"shape": "terminal"},
    description="An RF data source or sink of the testbench."))

# -- the environment and software ---------------------------------------------------------------------

register_node_kind(NodeKind(
    name="rf_source", match="waveflow.rfenv.nodes.RtSignalSource", role="environment",
    style={"shape": "antenna"},
    description="What a receiver hears from a ray-traced scene."))
register_node_kind(NodeKind(
    name="rf_channel", role="environment",
    match=("waveflow.rfenv.nodes.RtChannel", "waveflow.simulation.rf_tb.RfSampDelay"),
    style={"shape": "cloud"}, hover=_attrs("gain_db", "noise_figure_db", "filt_len"),
    description="The air between a DAC and an ADC: a ray-traced channel, or a plain delay."))
register_node_kind(NodeKind(
    name="processor", match="waveflow.cpu.processor.Processor", role="software",
    style={"shape": "cpu"},
    description="A calibrated general-purpose processor running software functions."))

# -- edges --------------------------------------------------------------------------------------------

register_edge_kind(EdgeKind(name="link", match="waveflow.hw.interface.Interface", fallback=True,
                            description="A link no other kind covers."))
register_edge_kind(EdgeKind(name="stream", match="waveflow.hw.interface.StreamIF",
                            hover=_attrs("bitwidth", "depth"), description="A stream (AXI-Stream / hls::stream)."))
register_edge_kind(EdgeKind(name="sob", match="waveflow.hw.interface.StreamOfBlocksIF",
                            hover=_attrs("depth"), description="A stream of blocks."))
register_edge_kind(EdgeKind(name="crossbar", hub=True,
                            match=("waveflow.hw.interface.CrossBarIF", "waveflow.hw.memif.AXIMMCrossBarIF"),
                            style={"shape": "bus"}, description="A crossbar: masters reach slaves by address."))
register_edge_kind(EdgeKind(name="axi_mm", match="waveflow.hw.memif.DirectMMIF",
                            hover=_attrs("bitwidth"), description="A direct AXI-MM link."))
register_edge_kind(EdgeKind(name="rf_samples", match="waveflow.hw.rf_sample_if.RFSampIF",
                            style={"line": "wave"}, hover=_attrs("n_ch", "blksize", "complex_samp"),
                            description="RF samples between a converter and the air."))
register_edge_kind(EdgeKind(name="irq", match="waveflow.hw.irq.IrqIF", style={"line": "dotted"},
                            description="An interrupt line."))
register_edge_kind(EdgeKind(name="bram", match="waveflow.hw.bram.BramIF",
                            description="A BRAM port."))
register_edge_kind(EdgeKind(name="acked_stream", match="waveflow.hw.reverse_stream.AckedStreamIF",
                            description="A stream with an acknowledgement stream back."))
register_edge_kind(EdgeKind(name="credit", match="waveflow.hw.reverse_stream.CreditStreamIF",
                            description="A credit stream: data forward, credits back."))
register_edge_kind(EdgeKind(name="routed_credit", match="waveflow.hw.mm_credit.MmCreditStreamIF",
                            style={"line": "dashed"},
                            description="A credit stream routed over the bus: the logical link; its "
                                        "physical path runs through the bus writers and the crossbar."))
register_edge_kind(EdgeKind(name="locked_mem", match="waveflow.hw.locked_mem.LockedT2pMemIF",
                            description="A locked two-port memory: two streams and two BRAM ports."))
register_edge_kind(EdgeKind(name="mm_view", match="waveflow.hw.mm_host._MmViewIF",
                            style={"line": "dotted"}, description="A host's view of a queue or register bank."))
