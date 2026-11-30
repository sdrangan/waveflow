"""capture_build.py -- the capture and power detector's HLS top, one build root a bus width
(``plans/aoa_capture_rtl.md``).

The bus is a bank's width (each bank's port A is a bus word): ``rtl512/`` for one bank, ``rtl128/`` for
four -- one root a width, because the memory reader's and writer's tops (``mem_r_stream``,
``mem_w_stream``) have one name at every width.  In each: the generated headers (the stream utilities,
the design's messages, the complex int16 lane routines at 128 and 512 bits, the memory reader's and
writer's at the bus width), the hand-written body (``src/aoa_capture_task.h``, copied), each variant's
top and ``.tcl`` (``xczu48dr`` at 4 ns).  A variant is ``(n_banks, catch_up, n_cred)``: its top is
:func:`~examples.aoa_detect.capture.capture_kernel`'s name (``aoa_capture_1b_cu``, ...).

At ``C = 12``, two sample words a cycle (``plans/aoa_site_c12_rtl.md``), the roots are ``rtl512_c12/`` (two
banks of 512 bits) and ``rtl256_c12/`` (four of 256), with the block message at 12 channels and the lane
routines at 1,024 bits besides; a variant is ``(n_banks, catch_up, n_cred, R)`` (:data:`VARIANTS_C12`),
its top ``aoa_capture_c12_2b_cu_g1``, ... -- at ``C = 12`` the decide stage gates arrivals by sector
(:func:`gating`).  The buffer pool's tops (``plans/aoa_buffer_pool.md``) are in the same roots, a variant
``(n_banks, False, 16, R, "pool")`` (:data:`POOL_VARIANTS_C12`), its top ``aoa_capture_c12_2b_pool_r4_g1``

    python -m examples.aoa_detect.capture_build --banks 1 --csynth
    python -m examples.aoa_detect.capture_build --banks 2 --C 12 --csynth
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from examples.aoa_detect.capture import capture_kernel, kernel_top_spec
from waveflow.build.composite_gen import GEN_DIR, INCLUDE_DIR, render_tcl, render_top, tcl_path

HERE = Path(__file__).resolve().parent
PART = "xczu48dr-ffvg1517-2-e"
PERIOD_NS = 4.0
SRC_DIR = "src"
BODIES = ("aoa_capture_task.h",)
#: The variants Stage 1 builds: the design to build (one bank, catch-up) and its gates' others.
VARIANTS = ((1, True, 16), (1, False, 16), (4, True, 16), (4, False, 16), (1, True, 1))
#: At C = 12 (two words a cycle, plans/aoa_site_c12_rtl.md): ``(n_banks, catch_up, n_cred, R)``, both bank
#: counts, catch-up on and off, 16 credits and 4, the drop's one credit.
VARIANTS_C12 = ((2, True, 16, 8), (2, False, 16, 8), (4, True, 16, 8), (4, False, 16, 8), (2, True, 4, 8),
                (4, True, 4, 8), (2, True, 1, 8), (4, True, 1, 8))
#: The buffer pool at C = 12 (``plans/aoa_buffer_pool.md``): ``(n_banks, catch_up, n_cred, R, "pool")`` -- no
#: catch-up, the credits unused.  ``R = 4``, the design to start with, at both bank counts; and ``R = 1``, the
#: smallest pool (2 buffers free a bank at 2 x 512, 1 at 4 x 256), the only one a channel's single held
#: buffer can exhaust: the drops' gate.
POOL_VARIANTS_C12 = ((2, False, 16, 4, "pool"), (4, False, 16, 4, "pool"), (2, False, 16, 1, "pool"),
                     (4, False, 16, 1, "pool"))
#: The pool with catch-up (``plans/aoa_buffer_pool.md``, *Decisions after step 1*): R = 4 at both bank counts;
#: R = 1, where a hold finds no buffer free (its gate); and R = 2 and 8, the design space's others (the decide
#: body's loops are as deep as its free lists make them, so its end of block is measured at each).
POOL_CU_VARIANTS_C12 = tuple((nb, True, 16, R, "pool") for R in (4, 1, 2, 8) for nb in (2, 4))


def variant_fields(variant) -> tuple:
    """``(n_banks, catch_up, n_cred[, R[, store]])`` -> all five (``R`` 8 and ``store`` ``"ring"`` by default)."""
    nb, cu, nc, *rest = variant
    return int(nb), bool(cu), int(nc), int(rest[0]) if rest else 8, str(rest[1]) if len(rest) > 1 else "ring"


def bus_bits(n_banks: int, C: int = 8) -> int:
    """A bank's width, the bus's: 512 bits across the banks a word a cycle (C = 8), 1,024 two words a
    cycle (C = 12)."""
    return (1024 if int(C) == 12 else 512) // int(n_banks)


def root_of(n_banks: int, C: int = 8) -> Path:
    """The build root of a bank count: one a bus width (and a root of its own at C = 12, whose headers
    -- its block message, the lane routines at 1,024 bits -- C = 8's builds do not take)."""
    return HERE / (f"rtl{bus_bits(n_banks, C)}" + ("" if int(C) == 8 else f"_c{int(C)}"))


def gating(C: int) -> dict:
    """The sector gate of arrivals a ``C``-channel body is built with: at ``C = 12`` the three-sector
    site's (``dse.oracle.SITE_GATE``, the user's decision of 2026-11-30: ``n_sect`` 3, ``gate_shift`` 1),
    none at 8."""
    if int(C) != 12:
        return {}
    from examples.aoa_detect.dse.oracle import SITE_GATE

    return dict(SITE_GATE)


def top_of(n_banks: int, catch_up: bool, n_cred: int = 16, R: int = 8, C: int = 8, store: str = "ring") -> str:
    return capture_kernel(n_banks, catch_up, n_cred, R=R, C=C, store=store, **gating(C)).cpp_kernel_name


def schema_classes(C: int = 8):
    """Every message the body and its benches serialize, dependencies first."""
    from examples.aoa_detect.schemas import (
        BlockEnergy,
        ChStateField,
        Counters,
        EnergyArray,
        KindField,
        Notification,
        SlotHeader,
        StateMsg,
        Thresholds,
    )

    out = [KindField, ChStateField, Notification, StateMsg, Thresholds, Counters, SlotHeader,
           EnergyArray, BlockEnergy]
    if int(C) != 8:                       # the block message at C channels, and its array
        from examples.aoa_detect.schemas import block_energy

        be = block_energy(C)
        out += [be.elements["energy"]["schema"], be]
    if int(C) == 12:                      # the buffer pool's allocation message, and its array
        from examples.aoa_detect.schemas import buf_alloc

        ba = buf_alloc(C)
        out += [ba.elements["buf"]["schema"], ba]
    return out


def sample_element():
    """The complex int16 sample, naming ``include/`` so its lane routines land beside the other headers
    (the same C++ type and namespace as ``ring.CInt16``)."""
    from waveflow.hw.complexfield import ComplexField
    from waveflow.hw.dataschema import IntField

    return ComplexField.specialize(IntField.specialize(16, signed=True), include_dir=INCLUDE_DIR)


def generate(n_banks: int, variants=None, root: Path | None = None, C: int = 8) -> Path:
    """Everything before csynth under *root* for the variants of *n_banks* banks (at *C* channels: a
    variant is then ``(n_banks, catch_up, n_cred, R)``)."""
    from waveflow.build.build import BuildConfig, BuildDag
    from waveflow.build.streamutils import StreamUtilsStep
    from waveflow.calib.fixtures.bram_window_contention import generate_readers
    from waveflow.hw.arrayutils import ArrayUtilsStep
    from waveflow.hw.dataschema import DataSchemaStep

    root = Path(root or root_of(n_banks, C))
    root.mkdir(parents=True, exist_ok=True)
    bw = bus_bits(n_banks, C)
    generate_readers(root, bw)
    widths = sorted({128, bw, 512} | ({1024} if int(C) == 12 else set()))
    inner = BuildDag()
    inner.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    from waveflow.hw.dataschema import DataList

    for cls in schema_classes(C):
        # Every message framed too (read / write_framed_stream): BlockEnergy crosses the kernel's
        # internal edge, and a composite of the design's devices carries the others on its own.
        inner.add(DataSchemaStep(cls, word_bw_supported=widths, include_dir=INCLUDE_DIR,
                                 framed=issubclass(cls, DataList)))
    inner.add(ArrayUtilsStep(sample_element(), widths))
    res = inner.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = [n for n, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"aoa capture generate: {bad}")
    (root / SRC_DIR).mkdir(exist_ok=True)
    for name in BODIES:
        src, dst = HERE / SRC_DIR / name, root / SRC_DIR / name
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            shutil.copyfile(src, dst)
    every = VARIANTS if int(C) == 8 else VARIANTS_C12
    for v in (variants or [v for v in every if v[0] == n_banks]):
        nb, cu, nc, R, store = variant_fields(v)                        # (n_banks, catch_up, n_cred[, R[, store]])
        spec = kernel_top_spec(nb, cu, nc, R, C=C, store=store, **gating(C))
        for path, text in ((root / GEN_DIR / f"{spec.top_name}.cpp", render_top(spec)),
                           (tcl_path(root, spec.top_name),
                            render_tcl(spec.top_name, part=PART, period_ns=PERIOD_NS))):
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                path.write_text(text, encoding="utf-8")
    return root


def csynth(n_banks: int, catch_up: bool, n_cred: int = 16, root: Path | None = None, R: int = 8,
           C: int = 8, store: str = "ring"):
    """Vitis HLS csynth of one variant's top under *root* (generated first): the completed process."""
    from waveflow.toolchain import toolchain

    root = Path(root or root_of(n_banks, C))
    generate(n_banks, [(n_banks, catch_up, n_cred, R, store)], root, C=C)
    top = top_of(n_banks, catch_up, n_cred, R, C, store)
    return toolchain.run_vitis_hls(tcl_path(root, top), work_dir=root, capture_output=True)


def report_dir(n_banks: int, catch_up: bool, n_cred: int = 16, R: int = 8, C: int = 8,
               root: Path | None = None, store: str = "ring") -> Path:
    top = top_of(n_banks, catch_up, n_cred, R, C, store)
    return Path(root or root_of(n_banks, C)) / f"{top}_proj" / "solution1" / "syn" / "report"


def main(argv=None) -> None:     # pragma: no cover - driven by the gates and by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--banks", type=int, choices=(1, 2, 4), default=1)
    ap.add_argument("--no-catch-up", action="store_true")
    ap.add_argument("--cred", type=int, default=16)
    ap.add_argument("--R", type=int, default=8)
    ap.add_argument("--C", type=int, choices=(8, 12), default=8)
    ap.add_argument("--pool", action="store_true", help="the buffer pool (C = 12, no catch-up)")
    ap.add_argument("--csynth", action="store_true")
    a = ap.parse_args(argv)
    if a.csynth:
        r = csynth(a.banks, not (a.no_catch_up or a.pool), a.cred, R=a.R, C=a.C,
                   store="pool" if a.pool else "ring")
        print((r.stdout or "")[-3000:])
    else:
        print(generate(a.banks, C=a.C))


if __name__ == "__main__":     # pragma: no cover
    main()
