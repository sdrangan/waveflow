"""Copies of a block's C++ -- so two identical blocks in one top keep their state apart.

A generated top instantiates each leaf as an ``hls::task`` of its body, and a body keeps its state
across firings in function ``static`` variables.  Two leaves that resolve to the **same** function --
the same name, the same template arguments, the same port widths -- are one C++ function, so they share
one set of those statics.  csynth either refuses it ("feedback dependence ... for static variable",
``StreamDispatch``, ``CgWorker``) or, worse, accepts it and the RTL deadlocks (two ``SsrFft`` of one
configuration: ``plans/ssr_fft_as_block.md``).

The fix is a *copy*: the block emits its body under a distinct name or template argument, so each copy
is its own function with its own statics.  A block that can do so inherits :class:`HlsCopy`; its
``hls_instance`` says which copy it is (0 is the untagged form every existing build has).

:func:`assign_hls_copies` numbers the copies, so a designer writes two identical blocks and nothing
else.  It is a pure function of the composite's structure -- children in ``add_comp`` order -- so every
fresh copy of a design (the harness's, the build's) numbers the same way.  :func:`composite_top_spec`
calls it before deriving a top, and a build that writes a block's sources calls it first too.

A leaf whose body keeps no state declares ``hls_stateless = True``: two of them sharing a function is
correct and cheaper, and is left alone (``RfSampIngress`` in a two-channel pass-through).  Every other
duplicate that no :class:`HlsCopy` owner can separate is a :class:`LoweringError` at build time, never a
silent csynth pass.
"""
from __future__ import annotations

from typing import ClassVar


class HlsCopy:
    """A block whose C++ comes in numbered copies, each its own function with its own statics.

    ``hls_instance`` is a class default an instance overrides, not a field: an untagged block keeps
    exactly the identity it had (its structure signature and calibration key do not move), and the
    copy is excluded from the signature as context (``elaborate._CONTEXT_ATTRS``) -- which copy a block
    uses is not what it is.  A composite (``SsrFft``) overrides :meth:`set_hls_copy` to hand the copy to
    its children, whose task functions it names.
    """

    hls_instance: ClassVar[int] = 0

    def set_hls_copy(self, k: int) -> None:
        self.hls_instance = int(k)


def _leaves(comp, path: tuple = ()) -> list[tuple]:
    """Every leaf of *comp*, each with the chain of composites above it (outermost first, the leaf
    itself last).  Into block functions too (``composite_gen.hls_block``), unlike ``kernel_tasks``: a
    block's tasks are still functions with statics, and two blocks' tasks can collide."""
    out: list[tuple] = []
    for sub in comp.ordered_subcomps:
        if getattr(sub, "sub_comps", None):
            out += _leaves(sub, path + (sub,))
        else:
            out.append((sub, path + (sub,)))
    return out


def _task_key(leaf) -> tuple:
    """What makes two leaves one C++ function: the name, the explicit template arguments, the header,
    and the width of every port (a templated body deduces its stream types from them)."""
    kt = leaf.kernel_task()
    widths = tuple(int(getattr(p, "bitwidth", 0) or 0)
                   for attr in kt.signature for p in getattr(leaf, attr).physical_endpoints())
    return (kt.task_fn, tuple(kt.template_args), kt.header, widths)


def _owner(path: tuple):
    """The nearest block, from the leaf outward, that can give its tasks a copy of their own."""
    for node in reversed(path):
        if isinstance(node, HlsCopy):
            return node
    return None


def _collisions(comp) -> list[list[tuple]]:
    groups: dict[tuple, list[tuple]] = {}
    for leaf, path in _leaves(comp):
        # A leaf with no body to place (a testbench model outside the cut) is the top generator's to
        # report, with its own message; it has no function to share.
        if getattr(leaf, "hls_stateless", False) or getattr(leaf, "kernel_task", None) is None:
            continue
        groups.setdefault(_task_key(leaf), []).append((leaf, path))
    return [g for g in groups.values() if len(g) > 1]


def assign_hls_copies(comp) -> None:
    """Number the copies of identical stateful blocks under *comp*, so no two share a function.

    Within each group of leaves that would be one function, the first owner keeps its copy and each
    later owner takes the smallest copy no owner in the group holds.  Renumbering an owner renames all
    its tasks, which can only remove collisions, so the loop ends; it is idempotent (a second call
    finds nothing).  A collision with no :class:`HlsCopy` owner to separate it raises.
    """
    from waveflow.build.composite_gen import LoweringError

    for _ in range(64):
        groups = _collisions(comp)
        if not groups:
            return
        changed = False
        for group in groups:
            owners: list = []
            for leaf, path in group:
                owner = _owner(path)
                if owner is None:
                    names = ", ".join(f"{type(lf).__name__} {lf.name!r}" for lf, _ in group)
                    raise LoweringError(
                        f"{type(comp).__name__}: {names} resolve to one C++ function "
                        f"({leaf.kernel_task().task_fn}), so they would share its static state -- csynth "
                        f"may refuse it, or pass it and the RTL deadlock.  Give the block numbered copies "
                        f"(inherit waveflow.build.hls_copies.HlsCopy and put hls_instance in its task's name "
                        f"or template arguments), or, if its body keeps no state, declare "
                        f"hls_stateless = True on it.")
                if not any(o is owner for o in owners):
                    owners.append(owner)
            used = {int(owners[0].hls_instance)}
            for owner in owners[1:]:
                k = int(owner.hls_instance)
                if k in used:
                    k = min(set(range(len(owners) + len(used) + 1)) - used)
                    owner.set_hls_copy(k)
                    changed = True
                used.add(k)
            if changed:
                break               # names moved: regroup before looking at the next group
        if not changed:
            # The leaves share a function, but within one owner: its own tasks collide, which no
            # numbering of owners can fix.
            leaf = groups[0][0][0]
            raise LoweringError(
                f"{type(comp).__name__}: {len(groups[0])} tasks of one block resolve to one C++ function "
                f"({leaf.kernel_task().task_fn}) and would share its static state; the block must name "
                f"them apart.")
    raise LoweringError(f"{type(comp).__name__}: numbering copies did not settle")  # pragma: no cover
