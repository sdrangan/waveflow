"""The reference examples' lists in ``docs/refexamples/index.md``, generated from ``examples/catalog.yaml``.

The page keeps its prose; the tables between the ``<!-- catalog:begin -->`` and ``<!-- catalog:end -->``
markers are written here, one row an entry, so the page cannot drift from the catalog.  Each block page's
*Records* line (between ``<!-- records:begin -->`` and ``<!-- records:end -->``) is written from its
entry's ``records`` the same way.
``tests/examples/test_catalog.py`` checks the page is current.  Regenerate with

    python -m examples.catalog_index
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "examples" / "catalog.yaml"
PAGE = REPO / "docs" / "refexamples" / "index.md"
BEGIN, END = "<!-- catalog:begin -->", "<!-- catalog:end -->"
#: A block page's line naming its records in the ledger, generated from the entry's ``records``.
REC_BEGIN, REC_END = "<!-- records:begin -->", "<!-- records:end -->"
GITHUB = "https://github.com/sdrangan/waveflow"


def _title(page: str) -> str:
    text = (REPO / page).read_text(encoding="utf-8")
    m = re.search(r"^title:\s*(.+)$", text, re.M)
    return m.group(1).strip().strip('"') if m else Path(page).parent.name


def _cell(s: str) -> str:
    return s.replace("|", "\\|").strip()


def _table(entries: list[dict], *, uses: bool) -> list[str]:
    head = "| example | what it shows | patterns | checked |" if not uses else \
           "| example | what it shows | drives | checked |"
    rows = [head, "|---|---|---|---|"]
    for e in entries:
        link = f"[{_title(e['page'])}](../{Path(e['page']).relative_to('docs').as_posix()})"
        third = ", ".join(f"`{u}`" for u in e["uses"]) if uses else ", ".join(e["patterns"])
        rows.append(f"| {link} | {_cell(e['summary'])} | {third} | {', '.join(e['checked'])} |")
    return rows


def entries() -> list[dict]:
    return [e for e in yaml.safe_load(CATALOG.read_text(encoding="utf-8"))["entries"] if e.get("page")]


def render_records(e: dict) -> str:
    """A block page's records line: where its measurements are filed, each a link into the repository."""
    if not e.get("records"):
        body = ("**Records:** none in the ledger yet: the numbers above are on these pages only, and "
                "an estimate starts from them.")
    else:
        links = []
        for r in e["records"]:
            path = Path(r)
            if any(c in path.name for c in "*?["):
                links.append(f"[`{path.parent.as_posix()}/`]({GITHUB}/tree/main/{path.parent.as_posix()}) "
                             f"(`{path.name}`)")
            elif (REPO / r).is_dir():
                links.append(f"[`{r}/`]({GITHUB}/tree/main/{r})")
            else:
                links.append(f"[`{r}`]({GITHUB}/blob/main/{r})")
        body = "**Records:** " + "; ".join(links) + "."
    return f"{REC_BEGIN}\n{body}\n{REC_END}"


def update_records(e: dict, text: str) -> str:
    """The block page with its records line current; inserted before *Estimating* the first time."""
    block = render_records(e)
    if REC_BEGIN in text:
        i, j = text.index(REC_BEGIN), text.index(REC_END) + len(REC_END)
        return text[:i] + block + text[j:]
    k = text.index("## Estimating a configuration not measured")
    return text[:k] + block + "\n\n" + text[k:]


def render() -> str:
    """The generated part of the page, markers included."""
    entries_ = entries()
    pats = [e for e in entries_ if e["kind"] == "pattern"]
    # The legacy host-launched path last: new designs do not start from it.
    pats.sort(key=lambda e: "host-launched" in e["patterns"])
    lib = [e for e in entries_ if e["kind"] == "block" and e.get("source") == "library"]
    tpl = [e for e in entries_ if e["kind"] == "block" and e.get("source") == "template"]
    out = [BEGIN, "", "## Patterns", "",
           "How to write your own kernel or device: the smallest checked design for each construct.", ""]
    out += _table(pats, uses=False)
    out += ["", "## Blocks", "", "A library block in a harness: how to drive it and what it costs.", ""]
    out += _table(lib, uses=True)
    if tpl:                                     # none since vecmult was archived (2026-12-19)
        out += ["", "## Templates", "",
                "A one-off datapath with no library block, measured so a similar block can be "
                "estimated: copy it and change it rather than import it.", ""]
        out += _table(tpl, uses=True)
    out += ["", END]
    return "\n".join(out)


def update(text: str) -> str:
    i, j = text.index(BEGIN), text.index(END) + len(END)
    return text[:i] + render() + text[j:]


def main() -> int:
    PAGE.write_text(update(PAGE.read_text(encoding="utf-8")), encoding="utf-8")
    for e in entries():
        if e["kind"] == "block":
            page = REPO / e["page"]
            page.write_text(update_records(e, page.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
