"""Every docs page's front matter must parse as YAML.

When it does not, Jekyll drops the whole front matter silently: the page loses its title, parent and
nav order, and lands at the top of the sidebar titled from its first heading.  That happened to
``docs/guide/dsp/ssr_fft/timing.md`` (a stray quote closing its summary), which showed up as a
top-level "Timing" entry.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

DOCS = Path(__file__).resolve().parents[2] / "docs"
_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def _pages():
    return sorted(p for p in DOCS.rglob("*.md") if _FRONT.match(p.read_text(encoding="utf-8")))


@pytest.mark.parametrize("page", _pages(), ids=lambda p: str(p.relative_to(DOCS)))
def test_front_matter_parses(page: Path):
    front = _FRONT.match(page.read_text(encoding="utf-8")).group(1)
    try:
        data = yaml.safe_load(front)
    except yaml.YAMLError as e:
        pytest.fail(f"{page.relative_to(DOCS)}: front matter is not valid YAML ({e.problem}, line "
                    f"{e.problem_mark.line + 1 if e.problem_mark else '?'})")
    assert isinstance(data, dict), f"{page.relative_to(DOCS)}: front matter is not a mapping"
