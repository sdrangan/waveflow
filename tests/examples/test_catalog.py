"""The examples catalog (``examples/catalog.yaml``) stays true to the code it describes.

``plans/examples_restructure.md`` stage 1.  The catalog is what the reference section, ``waveflow kb``
and the skills will read, so a claim in it that the repository no longer backs is a wrong answer handed
to an agent.  Each test here checks one kind of claim against the tree:

* the shape of every entry (kinds, the fields each kind needs, the pattern vocabulary);
* every path it names exists, and every glob matches something;
* every ``uses`` symbol is defined in ``waveflow/`` and appears in the entry's own code;
* every level in ``checked`` beyond pysim is reached by a listed test carrying that level's marker;
* every folder in ``examples/`` is either catalogued or named below with the reason it is not.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CATALOG = REPO / "examples" / "catalog.yaml"

KINDS = {"showcase", "pattern", "block"}
SOURCES = {"library", "template"}
REQUIRED = {"name", "kind", "dir", "page", "patterns", "uses", "tests", "checked", "summary"}
OPTIONAL = {"source", "records", "file", "trap"}

#: A level of ``checked`` and the markers a listed test may carry to reach it.  pysim needs no marker.
#: csynth is reached by an xsi test too: every xsi gate synthesizes the RTL it drives.
LEVEL_MARKERS = {
    "pysim": set(),
    "csim": {"vitis"},
    "cosim": {"vitis"},
    "csynth": {"vitis", "xsi"},
    "xsi": {"xsi"},
    "sionna": {"sionna"},
    "gem5": {"gem5"},
}

#: The folders of ``examples/`` that are not catalogued, and why (the plan's "Out of examples/" table).
#: A new folder must land in the catalog or here.
NOT_CATALOGUED = {
    # guide snippets: code the guide quotes (toy, interface, memory, schemas, timing, block_scale)
    "snippets": "the code the guide quotes, not examples",
    # the Denver scene: aoa_detect's workload (a showcase reads it, so it stays beside the examples)
    "data": "shared data: the Denver scene aoa_detect traces",
    # retired: to delete
    "regmap": "retired", "shared_mem": "retired", "simdcore": "retired",
    "simdcore_cg": "retired", "simdcore_mf": "retired", "vmac": "retired",
    "rf_loopback": "retired once folded into rf_blk_delay",
}

CODE_SUFFIXES = {".py", ".h", ".hpp", ".cpp", ".tpp", ".v", ".sv"}
MARK_RE = re.compile(r"\bmark\.(vitis|xsi|sionna|gem5|vivado)\b")


def _load() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8"))


CAT = _load()
ENTRIES = CAT["entries"]
IDS = [e["name"] for e in ENTRIES]


def _code_text(entry: dict) -> str:
    """Every code file under the entry's ``dir``.  An entry's ``file`` says where to start reading, not
    where it ends: ``stream_kernel_mm.py`` uses the queues ``stream_kernel.py`` declares."""
    root = REPO / entry["dir"]
    parts = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix in CODE_SUFFIXES and "gen" not in p.relative_to(root).parts:
            parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


_WAVEFLOW_TEXT: str | None = None


def _waveflow_defines(symbol: str) -> bool:
    global _WAVEFLOW_TEXT
    if _WAVEFLOW_TEXT is None:
        _WAVEFLOW_TEXT = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in (REPO / "waveflow").rglob("*.py")
        )
    pat = rf"^(class|def)\s+{re.escape(symbol)}\b|^{re.escape(symbol)}\s*[:=]"
    return re.search(pat, _WAVEFLOW_TEXT, re.MULTILINE) is not None


# ---- shape ---------------------------------------------------------------------------------------


def test_top_level():
    assert CAT["version"] == 1
    assert isinstance(CAT["patterns"], dict) and CAT["patterns"]
    assert isinstance(ENTRIES, list) and ENTRIES


def test_names_unique():
    dupes = {n for n in IDS if IDS.count(n) > 1}
    assert not dupes, f"duplicate names: {sorted(dupes)}"


def test_pages_unique():
    pages = [e["page"] for e in ENTRIES if e["page"]]
    dupes = {p for p in pages if pages.count(p) > 1}
    assert not dupes, f"two entries claim one page: {sorted(dupes)}"


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_entry_shape(entry):
    keys = set(entry)
    assert REQUIRED <= keys, f"missing {sorted(REQUIRED - keys)}"
    assert keys <= REQUIRED | OPTIONAL, f"unknown {sorted(keys - REQUIRED - OPTIONAL)}"
    assert entry["kind"] in KINDS
    if entry["kind"] == "block":
        assert entry.get("source") in SOURCES, "a block names its source: library or template"
        assert "records" in entry, "a block says where its costs are (an empty list if nowhere yet)"
    else:
        assert "source" not in entry and "records" not in entry, "source and records are for blocks"
    for field in ("patterns", "uses", "tests", "checked"):
        assert isinstance(entry[field], list), field
    assert entry["summary"].strip()
    assert set(entry["checked"]) <= set(LEVEL_MARKERS), f"unknown level in {entry['checked']}"


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_patterns_in_vocabulary(entry):
    unknown = set(entry["patterns"]) - set(CAT["patterns"])
    assert not unknown, f"tags not in the vocabulary: {sorted(unknown)}"


def test_every_pattern_used():
    used = {t for e in ENTRIES for t in e["patterns"]}
    unused = set(CAT["patterns"]) - used
    assert not unused, f"vocabulary tags no entry uses: {sorted(unused)}"


# ---- paths ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_paths_exist(entry):
    assert (REPO / entry["dir"]).is_dir(), entry["dir"]
    if entry.get("file"):
        f = REPO / entry["file"]
        assert f.is_file(), entry["file"]
        assert f.is_relative_to(REPO / entry["dir"]), "file lies outside dir"
    if entry["page"]:
        assert (REPO / entry["page"]).is_file(), entry["page"]
    for t in entry["tests"]:
        assert (REPO / t).is_file(), t
    for r in entry.get("records", []):
        assert list(REPO.glob(r)), f"records glob matches nothing: {r}"


@pytest.mark.parametrize("entry", [e for e in ENTRIES if e["page"]], ids=lambda e: e["name"])
def test_page_names_its_dir(entry):
    """A page's ``example_dir:`` front matter (what ``waveflow kb`` reads today) agrees with the entry."""
    text = (REPO / entry["page"]).read_text(encoding="utf-8")
    m = re.search(r"^example_dir:\s*(\S+)", text, re.MULTILINE)
    assert m, f"{entry['page']} has no example_dir"
    assert m.group(1).rstrip("/") == entry["dir"]


# ---- claims about the code -----------------------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_uses_are_waveflow_symbols(entry):
    missing = [s for s in entry["uses"] if not _waveflow_defines(s)]
    assert not missing, f"not defined in waveflow/: {missing}"


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_uses_appear_in_code(entry):
    text = _code_text(entry)
    missing = [s for s in entry["uses"] if not re.search(rf"\b{re.escape(s)}\b", text)]
    assert not missing, f"not used in {entry['dir']}: {missing}"


@pytest.mark.parametrize("entry", ENTRIES, ids=IDS)
def test_checked_levels_have_tests(entry):
    if entry["checked"]:
        assert entry["tests"], "a checked level needs a test that reaches it"
    marks = set()
    for t in entry["tests"]:
        marks |= set(MARK_RE.findall((REPO / t).read_text(encoding="utf-8", errors="replace")))
    for level in entry["checked"]:
        need = LEVEL_MARKERS[level]
        if need:
            assert marks & need, f"{level}: no listed test carries a {sorted(need)} marker"


# ---- completeness --------------------------------------------------------------------------------


def test_every_example_folder_accounted_for():
    # Folders that hold a tracked file: a folder left behind on disk by a move (a __pycache__, a build
    # output) is not an example.
    tracked = subprocess.run(["git", "ls-files", "examples"], cwd=REPO, capture_output=True,
                             text=True).stdout.split()
    folders = {p.split("/")[1] for p in tracked if p.count("/") >= 2} if tracked else \
        {p.name for p in (REPO / "examples").iterdir() if p.is_dir()}
    folders = {f for f in folders if not f.startswith((".", "_"))}
    catalogued = {Path(e["dir"]).name for e in ENTRIES}
    both = catalogued & set(NOT_CATALOGUED)
    assert not both, f"catalogued and also listed as not catalogued: {sorted(both)}"
    missing = folders - catalogued - set(NOT_CATALOGUED)
    assert not missing, f"folders neither catalogued nor in NOT_CATALOGUED: {sorted(missing)}"
    stale = set(NOT_CATALOGUED) - folders
    assert not stale, f"NOT_CATALOGUED names folders that no longer exist: {sorted(stale)}"


def test_the_reference_index_is_generated_from_the_catalog() -> None:
    """``docs/refexamples/index.md``'s tables are the catalog's pattern and block entries, current."""
    from examples import catalog_index

    page = catalog_index.PAGE.read_text(encoding="utf-8")
    assert catalog_index.update(page) == page, "stale: run python -m examples.catalog_index"
    for e in ENTRIES:
        if e["kind"] in ("pattern", "block") and e["page"]:
            assert f"../{e['page'][len('docs/'):]}" in page, e["name"]


@pytest.mark.parametrize("entry", [e for e in ENTRIES if e["kind"] == "block" and e["page"]],
                         ids=lambda e: e["name"])
def test_a_block_page_links_its_records(entry) -> None:
    """Each block page names where its measurements are filed, from the entry's ``records``, current."""
    from examples import catalog_index

    text = (REPO / entry["page"]).read_text(encoding="utf-8")
    assert catalog_index.render_records(entry) in text, \
        f"{entry['page']}: stale or missing Records line: run python -m examples.catalog_index"
