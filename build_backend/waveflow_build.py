"""Waveflow's build backend: setuptools, plus the knowledge bundle in every wheel.

``pyproject.toml`` names this module as the build backend (``backend-path``).  It
is ``setuptools.build_meta`` with two changes, for wheels and sdists only:

* **The knowledge bundle.**  Before building, the files the knowledge index reads
  (the guide, the example pages, the curated examples' sources) are copied into
  ``waveflow/_kb/`` (``waveflow/mcp/knowledge/bundle.py``), so ``waveflow kb``, the
  MCP server and the skills' lookups work from a wheel with no checkout -- from
  PyPI, or straight from GitHub with
  ``pip install git+https://github.com/sdrangan/waveflow``.  The copy is removed
  afterwards when it was made from a checkout, so it never sits in a developer's
  tree.  Built from an unpacked sdist (no ``docs/``), the sdist's own copy is used.
* **No top-level ``examples`` package.**  ``setup.py`` installs ``examples`` for
  editable installs only (so ``from examples.mem_copy ...`` resolves from any
  directory on a developer's machine); a wheel would otherwise put a package
  named ``examples`` into site-packages.  The examples travel in the bundle, as
  files to read.

``pip install -e .`` (``build_editable``) is setuptools unchanged.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from setuptools import build_meta as _orig
from setuptools.build_meta import *  # noqa: F401,F403  -- the rest of the PEP 517/660 hooks

_ROOT = Path(__file__).resolve().parent.parent
_KNOWLEDGE = _ROOT / "waveflow" / "mcp" / "knowledge"
_BUNDLE = _ROOT / "waveflow" / "_kb"

#: Read by setup.py: leave ``examples`` out of the packages.
WHEEL_ENV = "WAVEFLOW_BUILD_DIST"


def _load(name: str) -> object:
    """Import ``waveflow.mcp.knowledge.<name>`` from its file, without the packages above it.

    The packages' ``__init__`` modules import the whole index (and through it the
    rest of Waveflow), whose dependencies are not in pip's build environment.
    ``roots``, ``corpus`` and ``bundle`` need only the standard library.
    """
    full = f"waveflow.mcp.knowledge.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, _KNOWLEDGE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


@contextmanager
def _dist_build():
    """Write the bundle and mark the build as a distribution, for the hook's duration."""
    made = False
    if (_ROOT / "docs" / "guide").is_dir() and (_ROOT / "examples").is_dir():
        for name in ("roots", "corpus", "bundle"):
            _load(name)
        files = sys.modules["waveflow.mcp.knowledge.bundle"].write_bundle(_ROOT, _BUNDLE)
        print(f"waveflow_build: bundled {len(files)} knowledge files into waveflow/_kb")
        made = True
    elif not (_BUNDLE / "docs" / "guide").is_dir():
        raise RuntimeError(
            "waveflow_build: no docs/ and examples/ to bundle and no waveflow/_kb -- "
            "a wheel built from here would have no knowledge base"
        )
    old = os.environ.get(WHEEL_ENV)
    os.environ[WHEEL_ENV] = "1"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(WHEEL_ENV, None)
        else:
            os.environ[WHEEL_ENV] = old
        if made:
            import shutil

            shutil.rmtree(_BUNDLE, ignore_errors=True)


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    with _dist_build():
        return _orig.build_wheel(wheel_directory, config_settings, metadata_directory)


def build_sdist(sdist_directory, config_settings=None):
    with _dist_build():
        return _orig.build_sdist(sdist_directory, config_settings)
