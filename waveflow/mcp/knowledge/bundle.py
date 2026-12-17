"""The knowledge base shipped inside a wheel.

The index is normally built from the live checkout (:mod:`.roots`).  A wheel --
from PyPI, or ``pip install git+https://github.com/sdrangan/waveflow`` -- has no
checkout next to it, so the build copies exactly the files the index reads into
``waveflow/_kb/`` and :func:`.roots.repo_root` falls back to that tree.

"Exactly the files the index reads" is the index's own selection, not a second
list: the guide's and the example pages' markdown, and each curated example's
indexed sources (:func:`.corpus._toc_examples`).  Outside a git checkout (a
GitHub zip) every file is taken; inside one only tracked files are, so build
output never ships as if it were hand-written (the index cannot tag generated
files once git is gone).

Standard library only, plus :mod:`.corpus` and :mod:`.roots`: the build backend
(``build_backend/waveflow_build.py``) loads these by path in pip's isolated build
environment, where numpy and Waveflow's other dependencies are not installed.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from waveflow.mcp.knowledge.corpus import (
    _MARKDOWN,
    _SKIP_ALWAYS,
    _toc_examples,
    _tracked,
    _walk,
)

__all__ = ["BUNDLE_DIR", "bundle_files", "write_bundle"]

#: Where the bundle sits, relative to the ``waveflow`` package.
BUNDLE_DIR = "_kb"


def bundle_files(root: Path) -> list[str]:
    """Repo-relative paths of every file the index reads under *root*."""
    root = Path(root)
    out: set[str] = set()
    for base in (root / "docs" / "guide", root / "docs" / "examples"):
        if base.is_dir():
            for f in _walk(base, skip=_SKIP_ALWAYS):
                if f.suffix.lower() in _MARKDOWN:
                    out.add(f.relative_to(root).as_posix())
    for ex in _toc_examples(root).values():
        out.update(ex.files)
        out.update(ex.extra_files)
    tracked = _tracked(str(root))
    if tracked:
        out &= tracked
    return sorted(out)


def write_bundle(root: Path, dest: Path) -> list[str]:
    """Copy :func:`bundle_files` of *root* into *dest*, replacing what was there."""
    root, dest = Path(root), Path(dest)
    files = bundle_files(root)
    if dest.exists():
        shutil.rmtree(dest)
    for rel in files:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / rel, target)
    return files
