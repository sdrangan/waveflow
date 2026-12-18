"""The ``waveflow`` command.

CLI first, MCP as a thin wrapper.  Every knowledge tool is a plain Python
function; this module gives each one a terminal entry point so an agent with no
MCP support -- or a person debugging why a query missed -- can reach it without
starting a server.

    waveflow kb browse guide/custom_hooks
    waveflow kb search "error when TLAST arrives early"
    waveflow kb usage HostActivated
    waveflow kb examples
    waveflow kb example stream_inband --file poly.py
    waveflow kb doc docs/guide/custom_hooks/writing.md
    waveflow frames
    waveflow process                 # the generic process: choose a frame
    waveflow process stream_inband
    waveflow new-accel gain_clip --frame stream_inband
    waveflow blind-test --prompt evaluation/mcp_test/tiny_test.md
    waveflow skills list
    waveflow skills install              # into ./.claude/skills and ./.agents/skills
    waveflow init                        # set this project up for AI agents (skills, AGENTS.md, MCP)
    waveflow tools status                # gem5 / McPAT for the processor model's calibration
    waveflow tools install gem5 mcpat    # build them at their pinned versions (Docker)

Output is JSON by default, so the CLI and the MCP tools return the same thing;
``--text`` prints the human-readable rendering instead.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from waveflow.mcp.frames import waveflow_get_process, waveflow_list_frames
from waveflow.mcp.knowledge import (
    waveflow_browse,
    waveflow_find_usage,
    waveflow_get_doc,
    waveflow_get_example,
    waveflow_list_examples,
    waveflow_search,
)
from waveflow.mcp.scaffold import waveflow_new_accel_project

__all__ = ["build_parser", "main"]


# ---------------------------------------------------------------------------
# Text rendering
# ---------------------------------------------------------------------------


def _render(cmd: str, data: dict[str, Any]) -> str:
    if "error" in data and data.get("problems"):
        return "\n".join([f"error: {data['error']}"] + [f"  - {p}" for p in data["problems"]])
    if "error" in data:
        extra = {k: v for k, v in data.items() if k != "error"}
        tail = f"\n  {json.dumps(extra)}" if extra else ""
        return f"error: {data['error']}{tail}"

    out: list[str] = []
    if cmd == "search":
        for hit in data["hits"]:
            out.append(
                f"{hit['path']}:{hit['lines'][0]}-{hit['lines'][1]}"
                f"  [{hit['score']}]  {hit['heading']}"
            )
            for line in hit["snippet"].splitlines():
                out.append(f"    {line}")
            if hit.get("note"):
                out.append(f"    ({hit['note']})")
        if not data["hits"]:
            out.append("(no hits)")
    elif cmd == "browse":
        for section in data.get("sections", []):
            out.append(f"{section['section']:<10} {section['summary']}")
        for page in data.get("pages", []):
            out.append(f"{page['path']}\n    {page['title']} -- {page['summary']}")
        for sub in data.get("subsections", []):
            out.append(f"{sub['section']:<40} ({sub['n_pages']} pages)")
        for ex in data.get("examples", []):
            out.append(f"{ex['name']:<18} {ex['synopsis']}")
    elif cmd == "usage":
        if not data.get("found"):
            out.append(f"{data['symbol']}: not found")
            if data.get("suggestions"):
                out.append(f"  did you mean: {', '.join(data['suggestions'])}")
        else:
            out.append(f"{data['symbol']}: {data['n_uses']} uses")
            for example, entries in data["by_example"].items():
                out.append(f"  {example}")
                for e in entries:
                    where = f" in {e['in']}" if e.get("in") else ""
                    out.append(f"    {e['path']}:{e['line']}  {e['how']}{where}")
    elif cmd == "examples":
        for ex in data["examples"]:
            out.append(f"{ex['name']:<18} {ex['example_dir']}")
            out.append(f"    {ex['synopsis']}")
    elif cmd == "example":
        if "content" in data:
            return data["content"]
        ex = data["example"]
        out.append(f"{ex['name']}  ({ex['example_dir']})")
        out.append(f"  {ex['synopsis']}")
        for m in ex["modules"]:
            ports = ", ".join(f"{p['name']}:{p['interface']}" for p in m["ports"])
            out.append(f"  {m['name']:<24} {m['kind']}" + (f"  [{ports}]" if ports else ""))
        if ex["hook_files"]:
            out.append("  hooks: " + ", ".join(ex["hook_files"]))
        if ex["build_script"]:
            out.append(f"  build: {ex['build_script']}")
    elif cmd == "doc":
        return data["content"]
    elif cmd == "frames":
        for frame in data["frames"]:
            scaffold = "  [scaffold]" if frame["has_scaffold"] else ""
            out.append(f"{frame['name']:<18} {frame['choose_when']}{scaffold}")
            out.append(f"    pattern: {frame['pattern']}  references: "
                       + ", ".join(frame["reference_examples"]))
            out.append(f"    shape: {frame['shape']}")
            out.append(f"    flow:  {frame['flow']}")
            for prompt in frame["prompts"]:
                out.append(f"    {prompt['file']:<22} {prompt['synopsis']}")
    elif cmd == "process":
        return data["process"]
    elif cmd == "new-accel":
        out.append(f"Wrote {len(data['files'])} files to {data['directory']}")
        out.append(f"  from example: {data['source_example']}  frame: {data['frame']}")
        out.append("  read first:   " + ", ".join(data["read_first"]))
        out.append(f"  it runs now:  {data['next']}")
    elif cmd == "blind-test":
        out.append(
            f"{data['phases']} run(s), {', '.join(data['models']) or '?'}, "
            f"{data['tokens_in']:,} tokens in ({data['tokens_in_cached']:,} cached), "
            f"{data['tokens_out']:,} out"
        )
        out.append(f"  the agent's work: {data['folder']}")
        out.append(f"  read first:       {data['summary']}")
    elif cmd == "list" and "skills" in data:
        for s in data["skills"]:
            out.append(f"{s['name']}\n    {s['description']}")
    elif cmd in ("install", "status") and ("tools" in data or "tools_root" in data):
        for tool, rec in data.get("tools", {}).items():
            out.append(f"{tool} -> {rec.get('root')}")
            for st in rec.get("steps", []):
                what = st.get("cmd") or st.get("skipped") or st.get("commit", "")
                tag = " (dry run)" if st.get("dry_run") else (
                    f" ({st['seconds']} s)" if "seconds" in st else "")
                out.append(f"  {st['step']:<13} {what}{tag}")
        st = data if "tools_root" in data else data.get("status")
        if st:
            out.append(f"tools root: {st['tools_root']}")
            for tool in ("gem5", "mcpat"):
                e = st[tool]
                line = f"  {tool:<6} {'usable' if e['usable'] else 'not usable'}  {e['root']}"
                if "pinned" in e:
                    line += f"  commit {e['commit'][:8]} ({'pinned' if e['pinned'] else 'NOT the pinned one'})"
                out.append(line)
                if not e["usable"]:
                    out.append(f"         {e['why_not']}")
    elif cmd == "install":
        out += [f"installed {p}" for p in data["installed"]]
        if data["note"]:
            out.append(data["note"])
    elif cmd == "diagram":
        out.append(data["outline"])
        out += [f"warning: {w}" for w in data.get("warnings", []) if f"warning: {w}" not in data["outline"]]
        if data.get("diff"):
            out.append(data["diff"]["summary"])
        if data.get("written"):
            out.append(f"wrote {data['written']}")
    elif cmd == "timeline":
        out.append(f"wrote {data['written']}: {data['lanes']} lanes from {', '.join(data['sources'])}")
    elif cmd == "init":
        out.append(f"Set up {data['directory']} for AI coding agents")
        out += [f"  {state:<10} {path}" for path, state in data["files"].items()]
        if data["python"]:
            out.append(f"  MCP server runs with {data['python']}")
        out += [f"note: {n}" for n in data["notes"]]
        out.append(f"next: {data['next']}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="waveflow", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="group", required=True)

    kb = sub.add_parser("kb", help="search and read the guide and the examples")
    kb.add_argument("--text", action="store_true", help="human-readable output")
    kb.add_argument(
        "--root",
        help=(
            "repository root to index (default: this checkout). Sets "
            "WAVEFLOW_KB_ROOT, which is also how the MCP server is pointed "
            "at a different tree -- the tools themselves take no such "
            "argument, so a model cannot repoint the index."
        ),
    )
    kbsub = kb.add_subparsers(dest="cmd", required=True)

    p = kbsub.add_parser("browse", help="the doc tree, with titles and summaries")
    p.add_argument("section", nargs="?", help="e.g. guide, examples, guide/custom_hooks")

    p = kbsub.add_parser("search", help="BM25 over heading-sized chunks")
    p.add_argument("query")
    p.add_argument("--scope", default="all", choices=["all", "docs", "examples"])
    p.add_argument("-k", type=int, default=8)
    p.add_argument("--generated", action="store_true", help="include generated files")

    p = kbsub.add_parser("usage", help="every place a symbol is used")
    p.add_argument("symbol")
    p.add_argument("--generated", action="store_true")

    kbsub.add_parser("examples", help="every example card")

    p = kbsub.add_parser("example", help="one example card, or one whole file")
    p.add_argument("name")
    p.add_argument("--file", help="a file from the example, returned whole")

    p = kbsub.add_parser("doc", help="a whole doc page, or one section")
    p.add_argument("path")
    p.add_argument("--heading")

    # `frames` and `process` sit beside `kb` rather than under it: they are
    # the entry point for building something, not a way to look something up.
    frames = sub.add_parser("frames", help="the accelerator architectures on offer")
    frames.add_argument("--text", action="store_true")

    process = sub.add_parser(
        "process", help="the ordered steps for building in a frame"
    )
    process.add_argument("frame", nargs="?", default=None,
                         help="omit for the generic process and the frame menu")
    process.add_argument("--text", action="store_true")

    accel = sub.add_parser(
        "new-accel", help="scaffold an accelerator project that runs as generated"
    )
    accel.add_argument("name", help="lower_snake_case; becomes the module and kernel name")
    accel.add_argument("--frame", default=None,
                       help="required: a frame with a scaffold (see `waveflow frames`)")
    accel.add_argument("--dir", dest="directory", help="default: ./<name>")
    accel.add_argument("--text", action="store_true")

    blind = sub.add_parser(
        "blind-test",
        help="run a fresh Claude Code agent on a spec, unattended, and summarize what it did",
    )
    blind.add_argument("--prompt", help="the spec (.md); files it links to are copied too")
    blind.add_argument("--resume", action="store_true",
                       help="continue the interrupted or finished run in --folder (or the "
                       "default folder of --prompt): same session, same settings")
    blind.add_argument("--folder", help="a new, empty folder outside the Waveflow clone "
                       "(default: <clone>/../waveflow_blind_tests/<spec name>)")
    blind.add_argument("--message", help="the first message (default: build the spec in this folder)")
    blind.add_argument("--approve", default="Approved. Continue.",
                       help="reply sent when the agent stops for review (default: %(default)r)")
    blind.add_argument("--no-approve", action="store_true", help="stop after the first run")
    blind.add_argument("--rounds", type=int, default=1, help="approvals to send (default: 1)")
    blind.add_argument("--model", help="Claude model (default: Claude Code's default)")
    blind.add_argument("--allow", action="append", default=[],
                       help="extra allowed tool, e.g. 'Bash(make:*)'; repeatable")
    blind.add_argument("--permission-mode", help="default: acceptEdits")
    blind.add_argument("--timeout", type=float, help="hours per run (default: 4)")
    blind.add_argument("--force", action="store_true", help="reuse a non-empty folder / old log")
    blind.add_argument("--silent", action="store_true", help="do not print the agent's log while it runs")
    blind.add_argument("--no-waveflow", action="store_true",
                       help="the baseline arm: no MCP server, no Waveflow tools, the operator's "
                       "own Python, and a first message that says to use Vitis directly")
    blind.add_argument("--skills", action="append", default=[],
                       help="a skill folder (holding SKILL.md) or a folder of them, copied into "
                       "the trial folder's .claude/skills/ with the Skill tool allowed; repeatable "
                       "(e.g. waveflow/skills)")
    blind.add_argument("--files", action="append", default=[],
                       help="a file the agent is given, copied into the trial folder beside the "
                       "spec (e.g. schemas it must use); repeatable")
    blind.add_argument("--init", action="store_true",
                       help="run `waveflow init` on the trial folder first (skills, AGENTS.md, "
                       "CLAUDE.md), as a user would on their project")
    blind.add_argument("--text", action="store_true")

    skills = sub.add_parser("skills", help="the agent skills shipped with Waveflow")
    skillsub = skills.add_subparsers(dest="cmd", required=True)
    p = skillsub.add_parser("list", help="every shipped skill and its description")
    p.add_argument("--text", action="store_true")
    p = skillsub.add_parser("install", help="copy the skills into a project, for each agent")
    p.add_argument("--text", action="store_true")
    p.add_argument("names", nargs="*", help="skills to install (default: all)")
    p.add_argument("--dir", dest="directory", default=".", help="the project (default: .)")
    p.add_argument("--for", dest="targets", default="claude,agents",
                   help="comma-separated: claude (.claude/skills), agents (.agents/skills); "
                   "default: both")
    p.add_argument("--force", action="store_true", help="replace skills already installed")

    tools = sub.add_parser(
        "tools", help="gem5 and McPAT, the processor model's ground truth: where, and install")
    toolsub = tools.add_subparsers(dest="cmd", required=True)
    p = toolsub.add_parser("status", help="where each tool is looked for and whether it is usable")
    p.add_argument("--text", action="store_true")
    p = toolsub.add_parser("install", help="clone at the pinned commit and build in gem5's image")
    p.add_argument("names", nargs="*", default=["gem5", "mcpat"], help="gem5, mcpat (default: both)")
    p.add_argument("--root", help="install under ROOT/<tool> (default: WAVEFLOW_TOOLS_ROOT or "
                   "~/.local/share/waveflow/tools)")
    p.add_argument("--jobs", type=int, default=8, help="parallel build jobs (default 8)")
    p.add_argument("--force", action="store_true", help="rebuild steps whose output exists")
    p.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    p.add_argument("--text", action="store_true")

    diagram = sub.add_parser(
        "diagram",
        help="the block diagram of a module, system or simulation, or of a sketch "
             "(docs/guide/ai_tooling/diagrams.md)",
    )
    diagram.add_argument("target", help="module.path:name or file.py:name -- a callable returning an "
                                        "HwModule, HwSystem or Simulation (or one of them) -- or a "
                                        "sketch file (.yaml / .yml / .json) or a saved graph (.json)")
    diagram.add_argument("-o", "--out", help="where to write: an .html page (default "
                                             "<name>_diagram.html), or the graph as .json")
    diagram.add_argument("--json", action="store_true", dest="as_json",
                         help="print the graph as JSON instead of writing a page")
    diagram.add_argument("--against", help="a sketch (or saved graph) to compare the target with: the "
                                           "page colours what the build adds, drops or renames")
    diagram.add_argument("--platform", help="the calibration platform blocks are priced on (default "
                                            "xczu48dr_250mhz_vitis2025_1)")
    diagram.add_argument("--no-price", action="store_true", dest="no_price",
                         help="do not price the blocks (no resources in the hover cards)")
    diagram.add_argument("--text", action="store_true", help="print a text outline")

    timeline = sub.add_parser(
        "timeline",
        help="activity traces (pysim, RTL) as one interactive HTML page "
             "(docs/guide/timing/activity_trace.md)",
    )
    timeline.add_argument("files", nargs="+", help="activity files (.json), written by "
                                                   "ActivityTrace.save or the activity build step")
    timeline.add_argument("-o", "--out", help="the page (default: the first file's name with .html)")
    timeline.add_argument("--title", default="", help="the page's title")
    timeline.add_argument("--text", action="store_true")

    init = sub.add_parser(
        "init",
        help="set a project up for AI coding agents: skills, AGENTS.md / CLAUDE.md, MCP server",
    )
    init.add_argument("--dir", dest="directory", default=".", help="the project (default: .)")
    init.add_argument("--python", help="interpreter for the MCP server (default: this one)")
    init.add_argument("--no-mcp", action="store_true",
                      help="skip .mcp.json and .vscode/mcp.json")
    init.add_argument("--force-skills", action="store_true",
                      help="replace skills already installed (after upgrading Waveflow)")
    init.add_argument("--text", action="store_true")

    return parser


def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.group == "frames":
        return waveflow_list_frames()
    if args.group == "process":
        return waveflow_get_process(args.frame)
    if args.group == "new-accel":
        return waveflow_new_accel_project(
            args.name, frame=args.frame, directory=args.directory
        )
    if args.group == "blind-test":
        from waveflow.mcp.blind_test import run_blind_test

        return run_blind_test(
            args.prompt,
            args.folder,
            message=args.message,
            approve=None if args.no_approve else args.approve,
            rounds=args.rounds,
            model=args.model,
            extra_allowed=args.allow,
            permission_mode=args.permission_mode,
            timeout=None if args.timeout is None else args.timeout * 3600,
            force=args.force,
            silent=args.silent,
            resume=args.resume,
            no_waveflow=args.no_waveflow,
            skills=args.skills,
            files=args.files,
            init=args.init,
        )
    if args.group == "diagram":
        from waveflow.viz.target import diagram_command

        return diagram_command(args.target, out=args.out, as_json=args.as_json, against=args.against,
                               platform=args.platform, price=not args.no_price)
    if args.group == "timeline":
        from waveflow.viz.timeline import timeline_command

        return timeline_command(args.files, out=args.out, title=args.title)
    if args.group == "init":
        from waveflow.mcp.init_project import init_project

        return init_project(args.directory, python=args.python, mcp=not args.no_mcp,
                            force_skills=args.force_skills)
    if args.group == "tools":
        from pathlib import Path

        from waveflow.cpu.calib.tools import install, status

        if args.cmd == "status":
            return status()
        return install(args.names, root=Path(args.root) if args.root else None, jobs=args.jobs,
                       force=args.force, dry_run=args.dry_run)
    if args.group == "skills":
        from waveflow.mcp.skills import install_skills, list_skills

        if args.cmd == "list":
            return list_skills()
        return install_skills(args.directory, names=args.names or None, force=args.force,
                              targets=[t.strip() for t in args.targets.split(",") if t.strip()])

    if args.root:
        os.environ["WAVEFLOW_KB_ROOT"] = args.root

    if args.cmd == "browse":
        return waveflow_browse(args.section)
    if args.cmd == "search":
        return waveflow_search(
            args.query,
            scope=args.scope,
            k=args.k,
            include_generated=args.generated,
        )
    if args.cmd == "usage":
        return waveflow_find_usage(args.symbol, include_generated=args.generated)
    if args.cmd == "examples":
        return waveflow_list_examples()
    if args.cmd == "example":
        return waveflow_get_example(args.name, file=args.file)
    if args.cmd == "doc":
        return waveflow_get_doc(args.path, heading=args.heading)
    raise AssertionError(f"unhandled kb command {args.cmd!r}")


def _utf8_stdout() -> None:
    """Make stdout able to carry the docs.

    Everything this command prints is documentation or source, and both are
    full of ``->``-as-arrow, em dashes and box drawing.  A default Windows
    console is cp1252, so ``waveflow process`` died with a UnicodeEncodeError
    on character 5305 of its own output.  Replacing rather than failing: a
    mangled arrow is a far better outcome than no process text at all.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _utf8_stdout()
    data = _dispatch(args)
    if args.text:
        print(_render(getattr(args, "cmd", args.group), data))
    else:
        json.dump(data, sys.stdout, indent=2)
        sys.stdout.write("\n")
    return 1 if "error" in data else 0


if __name__ == "__main__":
    raise SystemExit(main())
