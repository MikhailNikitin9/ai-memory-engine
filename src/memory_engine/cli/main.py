"""`mem` — search, remember, notes, forget, eval, stats, status, connect, mcp, setup."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

from memory_engine import __version__
from memory_engine.adapters import project_config
from memory_engine.cli import mcp_stdio
from memory_engine.cli.client import EXIT_DOWN, Client, ServiceDown, down_text
from memory_engine.cli.connect import cmd_connect
from memory_engine.cli.setup import cmd_setup
from memory_engine.errors import EngineError
from memory_engine.pipeline import evaluation, stats

EXIT_USAGE = 2


def _checkout(arg: str | None) -> str:
    root = project_config.find_root(arg or Path.cwd())
    if root is None:
        raise EngineError(f"no {project_config.FILE_NAME} at or above {arg or Path.cwd()}")
    return str(root)


def _search_body(args: argparse.Namespace, checkout: str, query: str, client: str = "cli") -> dict[str, Any]:
    return {"checkout": checkout, "query": query, "preset": args.preset, "history": args.history, "client": client,
            "in": args.in_, "budget": getattr(args, "budget", None),
            "rerank": False if args.no_rerank else None,
            "detail": "full" if getattr(args, "full", False) else "short"}  # fmt: skip


def cmd_search(args: argparse.Namespace, client: Client) -> int:
    answer = client.call("POST", "/search", _search_body(args, _checkout(args.checkout), " ".join(args.query)))
    print(json.dumps(answer, ensure_ascii=False, indent=2) if args.json else answer["text"])
    return 0


def _container_memory(name: str) -> str:
    try:
        done = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name],
                              capture_output=True, timeout=20, check=False)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return done.stdout.decode().strip().split(" / ")[0] or "unknown"


def _mb(n: int) -> str:
    return f"{n / 1_048_576:.0f} MB"


def cmd_status(args: argparse.Namespace, client: Client) -> int:
    root = project_config.find_root(args.checkout or Path.cwd())
    status = client.call("POST", "/status", {"checkout": str(root) if root else None})
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0
    service = status["service"]
    print(f"service   up · {service['listen']} · pid {service['pid']} · memory {_mb(service['rss_bytes'])}")
    extensions = ", ".join(f"{k} {v}" for k, v in sorted(status["extensions"].items()))
    print(f"database  up · {_mb(status['database_bytes'])} on disk · container memory "
          f"{_container_memory(client.settings.container)} · extensions: {extensions}")  # fmt: skip
    missing = "; ".join(f"{k} ({v})" for k, v in status["legs"]["not_available"].items())
    print(f"legs      {', '.join(status['legs']['available'])} · not available: {missing or 'none'}")
    e = status["embedding"]
    if not e.get("installed", True):
        print(f"model     {e['provider']}: not installed — run `mem setup`; searches use the word legs only")
    elif e.get("loaded"):
        print(f"model     {e['provider']}: loaded · pid {e['pid']} · memory {_mb(e['rss_bytes'])} "
              f"(peak {_mb(e['peak_rss_bytes'])}) · stops after {e['idle_seconds']:.0f} s without use")  # fmt: skip
    else:
        print(f"model     {e['provider']}: installed, not loaded (loads on the next search; "
              f"loaded {e.get('loads', 0)} times, stopped when idle {e.get('unloads', 0)} times)")  # fmt: skip
    r = status["reranker"]
    if not r.get("installed", True):
        print(f"reranker  {r['provider']}: not installed — run `mem setup`; answers say the reranker did not run")
    elif r.get("loaded"):
        print(f"reranker  {r['provider']}: loaded · pid {r['pid']} · memory {_mb(r['rss_bytes'])} "
              f"(peak {_mb(r['peak_rss_bytes'])}) · stops after {r['idle_seconds']:.0f} s without use")  # fmt: skip
    else:
        print(f"reranker  {r['provider']}: installed, not loaded (loads on the next search unless "
              f"`--preset fast`; loaded {r.get('loads', 0)} times)")  # fmt: skip
    for p in status["projects"]:
        print(f"project   {p['name']}: {p['checkouts']} checkouts, {p['files']} files "
              f"({p['history_files']} history), {p['chunks']} chunks, {p['identifiers']} identifiers")  # fmt: skip
    checkout = status["checkout"]
    if checkout is None:
        print("checkout  none here (no memory.toml at or above this folder)")
    elif checkout.get("registered") is False:
        print(f"checkout  {checkout['root']}: not indexed yet — the first search indexes it")
    else:
        print(f"checkout  {checkout['root']}: project {checkout['project']}, HEAD {checkout['head'] or 'none'}, "
              f"{checkout['files']} files, last seen {checkout['seen_at'][:19]}")  # fmt: skip
        without = checkout["sections_without_vector"]
        print(f"vectors   {checkout['sections'] - without} of {checkout['sections']} sections"
              + (f" — {without} have no vector yet (the next search embeds them)" if without else ""))
        g = checkout.get("graph")
        if g:
            print(f"graph     {g['nodes']} nodes, {g['edges']} edges ({g['extracted_edges']} extracted), "
                  f"{g['symbols']} symbols · built {g['built_at']}"
                  + (f" at commit {g['built_at_commit'][:12]}" if g.get("built_at_commit")
                     else " at an unknown commit")
                  + (f" — not the current HEAD {g['head'][:12]}: code links may be outdated" if g.get("stale")
                     else "")
                  + f", imported {g['imported_at'][:19]}")  # fmt: skip
        else:
            print("graph     none imported for this checkout (the next search imports it, or says why not)")
        print(f"decisions {checkout['decisions']} ({checkout['decisions_with_section']} point at their section)")
        print(f"notes     {checkout['notes']} live (agent-written; `mem notes` lists them)")
    return 0


def cmd_remember(args: argparse.Namespace, client: Client) -> int:
    files = [f for f in (args.files or "").split(",") if f.strip()]
    note = client.call("POST", "/notes", {"checkout": _checkout(args.checkout), "text": " ".join(args.text),
                                          "task": args.task or "", "files": files, "pin": args.pin})  # fmt: skip
    print(note["said"])
    return 0


def _age(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(seconds, 0) // 60:.0f} min"
    return f"{seconds / 3600:.0f} h" if seconds < 86400 else f"{seconds / 86400:.0f} d"


def cmd_notes(args: argparse.Namespace, client: Client) -> int:
    query = urllib.parse.urlencode({"checkout": _checkout(args.checkout)})
    found = client.call("GET", f"/notes?{query}")["notes"]
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2))
        return 0
    if not found:
        print("no notes for this project")
    now = time.time()
    for n in found:
        life = "pinned" if n["expires"] is None else f"expires in {_age(n['expires'] - now)}"
        first = (n["text"].splitlines() or [""])[0]
        print(f"{n['id']:>4} · {_age(now - n['created_at'])} old · {life} · branch {n['branch'] or 'none'}"
              f" · task {n['task'] or 'none'} · {first[:100]}")  # fmt: skip
    return 0


def cmd_forget(args: argparse.Namespace, client: Client) -> int:
    query = urllib.parse.urlencode({"checkout": _checkout(args.checkout)})
    client.call("DELETE", f"/notes/{args.id}?{query}")
    print(f"note {args.id} deleted")
    return 0


def _line(need: int | None) -> str:
    return "reported only" if need is None else f"line {need}"


def cmd_eval(args: argparse.Namespace, client: Client) -> int:
    checkout = _checkout(args.checkout)
    questions_file = args.questions or project_config.load(checkout).eval_questions
    if not questions_file:
        raise EngineError("no questions: set [eval] questions in memory.toml or pass --questions")
    path = Path(questions_file) if Path(questions_file).is_absolute() else Path(checkout) / questions_file
    try:
        questions = evaluation.parse_questions(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise EngineError(f"{path}: {exc}") from exc

    first = client.call("POST", "/search", _search_body(args, checkout, questions[0].q, stats.EVAL_CLIENT))
    print(f"project {first['project']} · checkout {checkout} · HEAD {first['head'] or 'none'} · "
          f"preset {args.preset} · {len(questions)} questions")  # fmt: skip
    if first["missing"]:
        print("not available: " + "; ".join(f"{k} ({v})" for k, v in first["missing"].items()))
    if first["left_out"]:
        print("left out of the ranking, first question: "
              + "; ".join(f"{k} ({v})" for k, v in first["left_out"].items()))  # fmt: skip
    for q in questions:  # warm-up pass: the numbers below are warm
        client.call("POST", "/search", _search_body(args, checkout, q.q, stats.EVAL_CLIENT))

    results = []
    for n, q in enumerate(questions, start=1):
        started = time.perf_counter()
        answer = client.call("POST", "/search", _search_body(args, checkout, q.q, stats.EVAL_CLIENT))
        ms = (time.perf_counter() - started) * 1000
        rank = evaluation.rank_of(q, answer["fragments"], answer["weak"], answer["related"])
        results.append(evaluation.Result(q, rank, answer["tokens"], ms))
        mark = "top1" if rank == 1 else f"top{rank}" if rank else "miss"
        # With the reranker on: its best score among the candidates of this question.
        best = f"  best {answer['rerank_best']:.4f}" if answer.get("rerank_best") is not None else ""
        if args.verbose or rank is None or rank > 5:
            got = answer["fragments"][0] if answer["fragments"] else None
            first_hit = f"{got['path']} · {got['heading_trail']}" if got else "nothing"
            want = f"{q.path} · {q.heading or ''}" if q.path else "no answer"
            print(f"{n:>2} {mark:<5} {q.kind:<10} {ms:>5.0f} ms {answer['tokens']:>5} tok{best}  {q.q[:70]}")
            print(f"            want: {want}\n            got:  {first_hit}{' (weak)' if answer['weak'] else ''}")
        else:
            print(f"{n:>2} {mark:<5} {q.kind:<10} {ms:>5.0f} ms {answer['tokens']:>5} tok{best}  {q.q[:70]}")

    s = evaluation.summarise(results, reranked=bool(first.get("reranked")))
    status = client.call("POST", "/status", {"checkout": checkout})
    print()
    for kind, (total, top5, top1) in sorted(s.by_kind.items()):
        print(f"  {kind:<10} top 5: {top5}/{total}   top 1: {top1}/{total}")
    print(f"top 5: {s.top5}/{s.total}   top 1: {s.top1}/{s.total}")
    print(f"answer tokens (estimate): median {s.median_tokens:.0f}, max {s.max_tokens} (budget "
          f"{evaluation.TOKEN_LINE})")  # fmt: skip
    print(f"query time, warm: median {s.median_ms:.0f} ms, max {max(r.ms for r in results):.0f} ms")
    e = status["embedding"]
    print(f"memory: service {_mb(status['service']['rss_bytes'])}, embedding model "
          f"{_mb(e.get('rss_bytes', 0))} (peak {_mb(e.get('peak_rss_bytes', 0))}), reranker "
          f"{_mb(status['reranker'].get('rss_bytes', 0))} (peak {_mb(status['reranker'].get('peak_rss_bytes', 0))}), "
          f"database container {_container_memory(client.settings.container)}")  # fmt: skip
    print("pass line, per kind:")
    for r in s.lines:
        parts = []
        if r.need3 is not None:
            parts.append(f"top 3: {r.top3}/{r.total} ({_line(r.need3)})")
        if r.need_found is not None:
            parts.append(f"in the answer: {r.found}/{r.total} ({_line(r.need_found)})")
        if r.line.kinds != ("none",):
            parts.append(f"top 5: {r.top5}/{r.total} ({_line(r.need5)})")
        # For a no-answer question "top 1" means the engine said it found nothing or only a weak match.
        parts.append(f"{'said so' if r.line.kinds == ('none',) else 'top 1'}: {r.top1}/{r.total} ({_line(r.need1)})")
        print(f"  {r.line.name:<15} {'  '.join(parts)}  {'met' if r.met else 'NOT met'}")
    tokens_ok = s.max_tokens <= evaluation.TOKEN_LINE
    time_ok = s.median_ms <= s.median_line
    print(f"  {'answer tokens':<15} max {s.max_tokens} (line {evaluation.TOKEN_LINE})  "
          f"{'met' if tokens_ok else 'NOT met'}")  # fmt: skip
    print(f"  {'warm median':<15} {s.median_ms:.0f} ms (line {s.median_line:.0f} ms)  "
          f"{'met' if time_ok else 'NOT met'}")  # fmt: skip
    print(f"pass line: {'met' if s.passed else 'NOT met'}")
    return 0 if s.passed else 1


def _repository() -> str | None:
    """The engine's repository as the installed package states it."""
    try:
        entries = importlib.metadata.metadata("memory-engine").get_all("Project-URL") or []
    except importlib.metadata.PackageNotFoundError:
        return None
    for entry in entries:
        name, _, url = entry.partition(",")
        if name.strip().lower() == "repository" and url.strip():
            return str(url.strip())
    return None


def cmd_stats(args: argparse.Namespace, client: Client) -> int:
    body = {"scope": "all" if args.all else "project", "period": args.period,
            "checkout": None if args.all else _checkout(args.checkout)}  # fmt: skip
    found = client.call("POST", "/stats", body)
    if not (args.export or args.share):
        print(json.dumps(found, ensure_ascii=False, indent=2) if args.json else found["text"])
        return 0
    report = stats.anonymous(found["projects"], args.period, __version__, platform.system(), platform.machine())
    if args.export:
        try:
            fd = os.open(args.export, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        except OSError as exc:
            raise EngineError(f"cannot write {args.export}: {exc.strerror}") from exc
        os.fchmod(fd, 0o600)  # also when the file was already there
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(f"wrote {args.export} — anonymous: counts per project-N, no project name, path or session id")
    if args.share:
        text, link = stats.share(report, _repository())
        print(text)
        if link:
            print("\nnothing is sent until you open the link and press send:")
            print(link)
    return 0


def cmd_mcp(_: argparse.Namespace, client: Client) -> int:
    mcp_stdio.serve(client, sys.stdin.buffer, sys.stdout.buffer)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mem", description="Search a project's knowledge.")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--checkout", help="project folder (default: nearest memory.toml above here)")

    def query_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--preset", default="default", choices=["fast", "default", "deep"],
                       help="fast: word legs only, no reranker; default: all legs, reranker over 10 "
                            "candidates; deep: over 20")
        p.add_argument("--no-rerank", action="store_true",
                       help="skip the reranker: the legs' own order, about ten times faster")
        p.add_argument("--history", action="store_true", help="include files marked as history")
        p.add_argument("--in", dest="in_", metavar="PREFIX", help="only paths starting with PREFIX")

    s = sub.add_parser("search", help="answer a question with pointers into the project")
    s.add_argument("query", nargs="+")
    common(s)
    query_options(s)
    s.add_argument("--budget", type=int, help="token budget of the answer (300-1500)")
    s.add_argument("--full", action="store_true",
                   help="the long layout: a quote for every fragment and the full header")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_search)

    e = sub.add_parser("eval", help="run the project's control questions; exit 1 below the pass line")
    common(e)
    query_options(e)
    e.add_argument("--questions", help="questions file (default: [eval] questions in memory.toml)")
    e.add_argument("--verbose", action="store_true", help="show expected and first hit for every question")
    e.set_defaults(run=cmd_eval)

    a = sub.add_parser("stats", help="how much the engine was used and what it returned (counts only)")
    common(a)
    a.add_argument("--all", action="store_true", help="every project, not only the one of the checkout")
    period = a.add_mutually_exclusive_group()
    for name, words in stats.PERIODS.items():
        if name != "all":
            period.add_argument(f"--{name}", dest="period", action="store_const", const=name, help=words)
    a.set_defaults(period="all")
    a.add_argument("--json", action="store_true")
    a.add_argument("--export", metavar="FILE", help="write an anonymous report (JSON, no project names) to FILE")
    a.add_argument("--share", action="store_true",
                   help="print the anonymous report and a link to send it yourself; the engine sends nothing")
    a.set_defaults(run=cmd_stats)

    t = sub.add_parser("status", help="service, database and index state")
    common(t)
    t.add_argument("--json", action="store_true")
    t.set_defaults(run=cmd_status)

    r = sub.add_parser("remember", help="keep a short note (at most 1 KB, no secrets) for later sessions",
                       description="Keeps a short note for later sessions. Never put credentials in a note: "
                                   "the secret scan is a safety net, not a guarantee.")
    r.add_argument("text", nargs="+")
    common(r)
    r.add_argument("--task", help="the task or ticket the note belongs to")
    r.add_argument("--files", metavar="A,B", help="files the note is about, relative to the checkout")
    r.add_argument("--pin", action="store_true", help="never expires")
    r.set_defaults(run=cmd_remember)

    n = sub.add_parser("notes", help="list the project's notes")
    common(n)
    n.add_argument("--json", action="store_true")
    n.set_defaults(run=cmd_notes)

    f = sub.add_parser("forget", help="delete a note of this project by its id")
    f.add_argument("id", type=int)
    common(f)
    f.set_defaults(run=cmd_forget)

    c = sub.add_parser("connect", help="look at a project and print what its agent should do to connect it "
                                       "(reads only, changes nothing)")  # fmt: skip
    c.add_argument("path", nargs="?", help="a folder of the project (default: here)")
    c.add_argument("--check", action="store_true",
                   help="one line per part of the connection; exit 1 when the settings or the index are missing")
    c.add_argument("--json", action="store_true")
    c.set_defaults(run=cmd_connect)

    m = sub.add_parser("mcp", help="MCP over stdin and stdout for clients without HTTP; forwards to the service")
    m.set_defaults(run=cmd_mcp)

    u = sub.add_parser("setup", help="install the database image, llama.cpp and the two models "
                                     "(the only command that uses the network)")  # fmt: skip
    u.add_argument("--check", action="store_true", help="download nothing: verify what is installed")
    u.set_defaults(run=cmd_setup)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.run(args, Client()))
    except ServiceDown as exc:
        print(f"mem: {down_text(exc)}", file=sys.stderr)
        return EXIT_DOWN
    except EngineError as exc:
        print(f"mem: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
