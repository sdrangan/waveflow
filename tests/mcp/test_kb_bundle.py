"""The knowledge bundle a wheel carries (``waveflow/mcp/knowledge/bundle.py``).

A wheel -- from PyPI, or ``pip install git+https://github.com/sdrangan/waveflow``
-- has no checkout next to it, so ``waveflow kb``, the MCP server and the skills'
lookups read ``waveflow/_kb/`` instead.  These gates hold that:

* the bundle is the index's own selection, so an index built from it is the
  checkout's index, page for page and chunk for chunk;
* a wheel built by the repo's backend carries the bundle, has no top-level
  ``examples`` package, and finds the bundle with no checkout around it.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from waveflow.mcp.knowledge.bundle import bundle_files, write_bundle
from waveflow.mcp.knowledge.corpus import _tracked, load_corpus
from waveflow.mcp.knowledge.roots import repo_root

ROOT = repo_root()


def _chunk_keys(corpus) -> set[tuple]:
    return {(c.path, c.text) for c in corpus.chunks}


def test_bundle_holds_the_guide_and_only_tracked_files() -> None:
    files = bundle_files(ROOT)
    assert "docs/guide/systems/index.md" in files
    assert any(f.startswith("examples/fft_corr/") for f in files)
    tracked = _tracked(str(ROOT))
    if tracked:  # in a checkout: build output never ships as if hand-written
        assert set(files) <= tracked


def test_index_from_the_bundle_is_the_checkouts_index(tmp_path: Path) -> None:
    write_bundle(ROOT, tmp_path / "_kb")
    bundled = load_corpus(tmp_path / "_kb", refresh=True)
    checkout = load_corpus(ROOT, refresh=True)
    assert bundled.pages.keys() == checkout.pages.keys()
    assert bundled.examples.keys() == checkout.examples.keys()
    assert _chunk_keys(bundled) == _chunk_keys(checkout)


def _can_build_offline() -> bool:
    return all(importlib.util.find_spec(m) for m in ("setuptools", "wheel", "pip"))


@pytest.mark.skipif(not _can_build_offline(), reason="needs setuptools, wheel and pip to build")
def test_the_wheel_carries_the_bundle_and_no_examples_package(tmp_path: Path) -> None:
    out = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
         "-q", str(ROOT), "-w", str(out)],
        check=True, cwd=tmp_path, stdin=subprocess.DEVNULL,
    )
    (whl,) = out.glob("pywaveflow-*.whl")
    names = zipfile.ZipFile(whl).namelist()
    top = {n.split("/")[0] for n in names}
    assert "examples" not in top, "a wheel must not install a top-level `examples` package"
    assert top <= {"waveflow"} | {t for t in top if t.endswith(".dist-info")}
    assert "waveflow/_kb/docs/guide/systems/index.md" in names
    assert not (ROOT / "waveflow" / "_kb").exists(), "the build must leave no bundle in the tree"

    # Unpacked outside any checkout, the package finds its bundle.
    site = tmp_path / "site"
    zipfile.ZipFile(whl).extractall(site)
    found = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]);"
         "from waveflow.mcp.knowledge.roots import repo_root; print(repo_root())",
         str(site)],
        check=True, cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    ).stdout.strip()
    assert Path(found) == site / "waveflow" / "_kb"
