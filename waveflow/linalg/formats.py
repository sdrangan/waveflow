"""formats.py — operand formats of the linear-algebra components, and how they reach C++.

A component takes each operand's fixed-point format explicitly, as a
:class:`~waveflow.utils.fixputils.Format`: width, integer bits, signedness, rounding and
saturation.  Formats are plain fields of the component, never an index into a registry.

How a format reaches the C++ body
---------------------------------
The framework names task instances and calibration keys from **integer** template arguments, so
a body cannot take a format, or a type, as one.  Each instance passes a single integer instead,
its **format id**, derived from the content of its formats (:func:`format_id`).  A build step
then renders, for every id in a design, one specialization of a traits template holding the
register typedefs and the memory element structs (:func:`render_traits_header`)::

    template <int ID> struct wf_systolic_traits;
    template <> struct wf_systolic_traits<1234567> {
        typedef ap_fixed<12, 3, AP_RND, AP_SAT> a_t;
        struct a_mem { ... };   // reads and writes a framed stream of memory elements
    };

Two instances with different formats get two ids, so they share one design.  Equal formats give
equal ids, and the same id with different content is refused.

The memory format
-----------------
An operand travels in messages as a complex element whose two parts are ``lane_bits`` wide, with
the register's integer bits (:func:`mem_format`).  Widening a ``W``-bit register to it only adds
fraction bits, so the conversion is exact both ways for ``W <= lane_bits``.
"""

from __future__ import annotations

import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar

from waveflow.hw.arrayutils import _array_utils_filename, _array_utils_namespace
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.fixpoint import FixedField
from waveflow.utils.fixputils import Format

#: The default width of each part of a memory element.
DEFAULT_LANE_BITS = 16
#: The file :func:`render_traits_header` output is written to.
TRAITS_HEADER = "wf_linalg_traits.h"


def ap_type(fmt: Format) -> str:
    """The ``ap_fixed`` (or ``ap_ufixed``) spelling of ``fmt``."""
    kind = "ap_fixed" if fmt.signed else "ap_ufixed"
    return f"{kind}<{fmt.W}, {fmt.int_bits}, {fmt.q_mode.value}, {fmt.o_mode.value}>"


def mem_format(fmt: Format, lane_bits: int = DEFAULT_LANE_BITS) -> Format:
    """The memory format of a register: ``lane_bits`` wide, with the register's integer bits.

    Both conversions are exact, so it carries no rounding or saturation mode of its own: two
    registers that differ only in their modes share one memory element type.
    """
    if fmt.W > lane_bits:
        raise ValueError(
            f"a {fmt.W}-bit register is wider than the {lane_bits}-bit lane"
        )
    return Format(int(lane_bits), fmt.int_bits, fmt.signed)


def mem_elem_type(
    fmt: Format, lane_bits: int = DEFAULT_LANE_BITS, include_dir: str | None = None
) -> type[ComplexField]:
    """``ComplexField[FixedField<mem_format(fmt)>]``, the element an operand travels as."""
    m = mem_format(fmt, lane_bits)
    kw = {} if include_dir is None else {"include_dir": include_dir}
    inner = FixedField.specialize(m.W, m.int_bits, m.signed, m.q_mode, m.o_mode, **kw)
    return ComplexField.specialize(inner, **kw)


def _canonical(fmt: Format) -> str:
    return f"{fmt.W},{fmt.int_bits},{int(fmt.signed)},{fmt.q_mode.value},{fmt.o_mode.value}"


def format_id(*parts: object) -> int:
    """A positive 31-bit integer derived from ``parts``, stable across runs and machines.

    ``Format`` parts are spelled canonically; everything else by ``str``.
    """
    text = "|".join(_canonical(p) if isinstance(p, Format) else str(p) for p in parts)
    return (zlib.crc32(text.encode()) & 0x7FFFFFFF) or 1


@dataclass(frozen=True)
class Traits:
    """One specialization ``template <> struct <family><id>`` of a component's traits.

    Parameters
    ----------
    family
        The C++ name of the traits template, e.g. ``"wf_systolic_traits"``.
    types
        ``(name, format)`` pairs rendered as ``typedef <ap_fixed> name;`` — registers and exact
        accumulators alike.
    mems
        ``(name, register format)`` pairs rendered as memory element structs ``name`` that read
        and write a framed stream of ``mem_format(format, lane_bits)`` elements -- or
        ``(name, register format, lanes)``, an element of its own lane width.
    lane_bits
        The width of each part of a memory element.
    The lane types of :class:`LaneTraits` are not a field here: a module's identity reads its attributes,
    so a field -- even empty -- would move every component's identity and orphan its calibration records.
    """

    family: str
    types: tuple[tuple[str, Format], ...]
    mems: tuple[tuple[str, Format], ...] = ()
    lane_bits: int = DEFAULT_LANE_BITS
    #: None here; :class:`LaneTraits` names them.
    lanes: ClassVar[tuple] = ()

    @property
    def id(self) -> int:
        """The format id: a hash of everything the specialization contains."""
        flat = [self.family, self.lane_bits]
        for kind, pairs in (("t", self.types), ("m", self.mems)):
            for name, fmt, *lanes in pairs:
                flat += [kind, name, fmt, *lanes]     # an element's own lanes only when it names them
        for name, fmt, widths in self.lanes:          # none: the id as before
            flat += ["l", name, fmt, *(int(w) for w in widths)]
        return format_id(*flat)

    def _mem_lanes(self, entry) -> int:
        return int(entry[2]) if len(entry) > 2 else int(self.lane_bits)

    def mem_elems(self, include_dir: str | None = None) -> list[type[ComplexField]]:
        """The memory element types of :attr:`mems`, without repeats, in order."""
        out: list = []
        for entry in self.mems:
            elem = mem_elem_type(entry[1], self._mem_lanes(entry), include_dir)
            if elem not in out:
                out.append(elem)
        return out

    def lane_elems(self, include_dir: str | None = None) -> list[tuple[type[ComplexField], tuple[int, ...]]]:
        """The element types of :attr:`lanes` and the word widths each is packed at, in order."""
        return [(mem_elem_type(fmt, int(fmt.W), include_dir), tuple(int(w) for w in widths))
                for _name, fmt, widths in self.lanes]

    def render(self, include_dir: str | None = None) -> str:
        """The specialization's C++ text."""
        lines = [f"template <> struct {self.family}<{self.id}> {{"]
        lines += [f"    typedef {ap_type(fmt)} {name};" for name, fmt in self.types]
        for entry in self.mems:
            ns = _array_utils_namespace(mem_elem_type(entry[1], self._mem_lanes(entry), include_dir))
            lines.append(_MEM_STRUCT.format(name=entry[0], ns=ns))
        for (name, _fmt, _widths), (elem, _w) in zip(self.lanes, self.lane_elems(include_dir), strict=True):
            lines.append(_LANE_STRUCT.format(name=name, ns=_array_utils_namespace(elem)))
        lines.append("};")
        return "\n".join(lines)


@dataclass(frozen=True)
class LaneTraits(Traits):
    """:class:`Traits` with lane types: ``(name, register format, word widths)``, each rendered as a struct
    ``name`` that sets and gets a lane of a word of complex register values (``value_type``, the register's
    bits) through the generated array utils of the element ``mem_format(format, format.W)``, specialized at
    those word widths -- the RTL systolic array's words (``systolic_traits`` at ``Pmax`` 1)."""

    lanes: tuple[tuple[str, Format, tuple[int, ...]], ...] = ()


_MEM_STRUCT = """\
    struct {name} {{
        typedef {ns}::value_type value_type;
        template <int WBW> static constexpr int lane_capacity() {{
            return {ns}::lane_capacity<WBW>();
        }}
        template <int WBW> static void read_framed_stream_lane(
            hls::stream<streamutils::framed_word<WBW> >& s, value_type* dst, int n,
            streamutils::tlast_status& tl) {{
#pragma HLS INLINE
            {ns}::read_framed_stream_lane<WBW>(s, dst, n, tl);
        }}
        template <int WBW> static void write_framed_stream_lane(
            const value_type* src, hls::stream<streamutils::framed_word<WBW> >& s, bool tlast,
            int n) {{
#pragma HLS INLINE
            {ns}::write_framed_stream_lane<WBW>(src, s, tlast, n);
        }}
        // Either TLAST-carrying word type: framed_word inside a composite, axi4s_word at a top.
        template <int WBW, typename WT> static void write_boundary_lane(
            const value_type* src, hls::stream<WT>& s, bool tlast, int n) {{
#pragma HLS INLINE
            {ns}::write_boundary_lane<WBW>(src, s, tlast, n);
        }}
    }};"""


_LANE_STRUCT = """\
    struct {name} {{
        typedef {ns}::value_type value_type;
        // Lane k of a word of WBW / (2 * the register's bits) lanes, through the generated array utils.
        // A lane at a time keeps a pipelined loop free of an array of std::complex, which csynth may split
        // into pieces it does not partition (Vitis HLS 2025.1, 17-bit lanes).
        template <int WBW> static void set(ap_uint<WBW>& w, int k, const value_type& v) {{
#pragma HLS INLINE
            {ns}::write_array_elem_impl<WBW>::write_lane(w, k, v);
        }}
        template <int WBW> static value_type get(const ap_uint<WBW>& w, int k) {{
#pragma HLS INLINE
            return {ns}::read_array_elem_impl<WBW>::run_lane(w, k);
        }}
        // The whole word from / to WBW / (2 * bits) lanes.
        template <int WBW> static void pack(const value_type* src, ap_uint<WBW>& w) {{
#pragma HLS INLINE
            {ns}::write_array_lane<WBW>(src, &w);
        }}
        template <int WBW> static void unpack(const ap_uint<WBW>& w, value_type* dst) {{
#pragma HLS INLINE
            {ns}::read_array_lane<WBW>(&w, dst);
        }}
    }};"""


#: The traits family of the systolic array (``SystolicEngine``'s core): its registers and the exact
#: types of the array.
SYSTOLIC_TRAITS = "wf_systolic_traits"
#: The traits family of a systolic multiply's message side: registers and memory elements.
SYSTOLIC_IO_TRAITS = "wf_systolic_io_traits"


def check_signed(name: str, *formats: Format) -> None:
    """The complex multiply takes signed formats only."""
    if not all(f.signed for f in formats):
        raise ValueError(f"{name}: the formats of A, B and C must be signed")


def systolic_traits(a: Format, b: Format, c: Format, Kmax: int, rtl_array: tuple[int, int, int] | None = None
                    ) -> Traits:
    """The traits of a systolic array with these formats: the registers and the exact types of the
    array -- ``ba_t`` (``B`` in the array, one bit wider for the negation), ``p_t`` (one complex
    product) and ``acc_t`` (a sum of ``Kmax`` products).  With *rtl_array* ``(R, C, L)`` (``Pmax`` 1,
    the array as RTL) also its words' lanes (:attr:`Traits.lanes`): ``a_lanes`` (``R`` of ``a_t``, the
    edge word's X), ``ba_lanes`` (``C`` of ``ba_t``, its B) and ``acc_lanes`` (``L`` of ``acc_t``, the
    group word); without, the traits and their id as before."""
    from waveflow.linalg import matmul as mm
    from waveflow.utils import complexutils as cx

    ba = cx.conj_format(b)
    acc = mm.acc_format(a, ba, Kmax)
    lanes = ()
    if rtl_array is not None:
        R, C, L = (int(v) for v in rtl_array)
        lanes = (("a_lanes", a, (2 * int(a.W) * R,)), ("ba_lanes", ba, (2 * int(ba.W) * C,)),
                 ("acc_lanes", acc, (2 * int(acc.W) * L,)))
    types = (
        ("a_t", a),
        ("b_t", b),
        ("c_t", c),
        ("ba_t", ba),
        ("p_t", cx.cmult_format(a, ba)),
        ("acc_t", acc),
    )
    return LaneTraits(SYSTOLIC_TRAITS, types, lanes=lanes) if lanes else Traits(SYSTOLIC_TRAITS, types)


def systolic_io_traits(
    a: Format, b: Format, c: Format, lane_bits: int = DEFAULT_LANE_BITS,
    c_lane_bits: int | None = None,
) -> Traits:
    """The traits of a systolic multiply's message side: the registers and their memory elements
    (``C``'s in lanes of ``c_lane_bits`` when it names a width of its own)."""
    c_mem = (("c_mem", c) if c_lane_bits in (None, int(lane_bits))
             else ("c_mem", c, int(c_lane_bits)))
    return Traits(
        SYSTOLIC_IO_TRAITS,
        (("a_t", a), ("b_t", b), ("c_t", c)),
        (("a_mem", a), ("b_mem", b), c_mem),
        int(lane_bits),
    )


#: The traits family of the systolic engine's ``GRAM`` output format (``SystolicEngine.c_gram``).
SYSTOLIC_GRAM_TRAITS = "wf_systolic_gram_traits"


def systolic_gram_traits(c_gram: Format) -> Traits:
    """``cg_t``: the register ``GRAM``'s output is rounded to, the width of ``c``."""
    return Traits(SYSTOLIC_GRAM_TRAITS, (("cg_t", c_gram),))


def unique_traits(traits: Iterable[Traits]) -> list[Traits]:
    """``traits`` without repeats, in order; raises if two differ but share a family and an id."""
    seen: dict[tuple[str, int], Traits] = {}
    for t in traits:
        key = (t.family, t.id)
        if key in seen and seen[key] != t:
            raise ValueError(
                f"format id collision in {t.family}: {t.id} names two different format sets"
            )
        seen.setdefault(key, t)
    return list(seen.values())


def render_traits_header(
    traits: Iterable[Traits], include_dir: str | None = None
) -> str:
    """:data:`TRAITS_HEADER`: the primary template of every family and one specialization per id."""
    traits = unique_traits(traits)
    includes = []
    for t in traits:
        for elem in [*t.mem_elems(include_dir), *(e for e, _w in t.lane_elems(include_dir))]:
            inc = f'#include "{_array_utils_filename(elem)}"'
            if inc not in includes:
                includes.append(inc)
    families = list(dict.fromkeys(t.family for t in traits))
    body = [f"template <int ID> struct {fam};" for fam in families]
    body += [t.render(include_dir) for t in traits]
    return (
        "// GENERATED by waveflow.linalg.build -- do not edit.\n"
        "// The register, accumulator and memory element types of each linear-algebra component\n"
        "// instance, keyed by its format id (waveflow/linalg/formats.py).\n"
        "#ifndef WF_LINALG_TRAITS_H\n"
        "#define WF_LINALG_TRAITS_H\n"
        "#include <ap_fixed.h>\n"
        '#include "hls_stream.h"\n'
        '#include "streamutils_hls.h"\n'
        + "".join(f"{inc}\n" for inc in includes)
        + "\n"
        + "\n\n".join(body)
        + "\n\n#endif  // WF_LINALG_TRAITS_H\n"
    )
