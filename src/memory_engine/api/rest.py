"""REST API and MCP. Binds to 127.0.0.1 only; every route except /health needs the local token."""

from __future__ import annotations

import hmac
import json
import os
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from memory_engine import __version__
from memory_engine.adapters import project_config
from memory_engine.adapters.git import GitRepository
from memory_engine.adapters.llamacpp.embedding import LlamaEmbeddingProvider
from memory_engine.adapters.llamacpp.reranker import LlamaReranker
from memory_engine.adapters.postgres import stats as pg_stats
from memory_engine.adapters.postgres import status as pg_status
from memory_engine.adapters.postgres.db import Database, is_unavailable
from memory_engine.adapters.postgres.graph import DecisionNotes, GraphRetriever
from memory_engine.adapters.postgres.notes import PostgresNoteStore
from memory_engine.adapters.postgres.retrievers import (
    ExactRetriever,
    FulltextRetriever,
    SectionNeighbours,
    SemanticRetriever,
)
from memory_engine.adapters.postgres.writer import PostgresIndexWriter
from memory_engine.adapters.sources.code import CheckoutCode
from memory_engine.adapters.sources.decisions_md import DecisionsMdSource
from memory_engine.adapters.sources.graphify import GraphifySource, file_notes
from memory_engine.adapters.sources.markdown import MarkdownSource
from memory_engine.api import mcp
from memory_engine.domain.config import preset, with_options
from memory_engine.domain.models import Note, Scope, commits_differ
from memory_engine.errors import EngineError
from memory_engine.pipeline import indexing
from memory_engine.pipeline import notes as session_notes
from memory_engine.pipeline import stats as usage_stats
from memory_engine.pipeline.search import search
from memory_engine.pipeline.vectors import VectorIndexer
from memory_engine.ports import EmbeddingProvider, Reranker, Retriever
from memory_engine.settings import HOST, Settings

UNAVAILABLE = {
    "graph": "no graph imported for this checkout",
    "rerank": "no reranker installed",
}


class SearchRequest(BaseModel):
    checkout: str
    query: str = Field(min_length=1, max_length=2000)
    preset: str = "default"
    history: bool = False
    in_: str | None = Field(default=None, alias="in")
    budget: int | None = Field(default=None, ge=300, le=1500)
    rerank: bool | None = None
    detail: Literal["short", "full"] = "short"
    # Who asks, for the usage statistics. Anything that is not a short plain label is ignored, not refused.
    session: Any = None
    client: Any = None


class StatusRequest(BaseModel):
    checkout: str | None = None


class StatsRequest(BaseModel):
    checkout: str | None = None
    # Left out: this session when the request names one, else the project of the checkout.
    scope: Literal["session", "project", "all"] | None = None
    period: Literal["today", "week", "month", "all"] = "all"
    session: Any = None
    client: Any = None  # sent by the stdio shim with every call; not used here


class RememberRequest(BaseModel):
    # The size rule is the engine's own (1 KB, with a message that says so), not a validation error.
    checkout: str
    text: str
    task: str = ""
    files: list[str] = Field(default_factory=list)
    pin: bool = False


def _day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


def _remembered(note: Note) -> str:
    life = "pinned, never expires" if note.expires is None else f"expires {_day(note.expires)}"
    where = f"branch {note.branch or 'none'}, commit {note.commit[:9] or 'none'}"
    files = f", files: {len(note.files)}" if note.files else ""
    return f"remembered as note {note.id} · {life} · {where}{files}"


def error_reply(exc: Exception) -> tuple[int, str]:
    """HTTP status and the one line shown to the caller; MCP shows the same line as a tool error."""
    if isinstance(exc, EngineError):
        return 400, str(exc)
    if is_unavailable(exc):
        return 503, "the engine's database is not reachable"
    return 500, f"{type(exc).__name__}: {exc}"


def _root(checkout: str) -> str:
    try:
        checkout.encode("utf-8")
        return str(Path(checkout).expanduser().resolve())
    except (ValueError, OSError, RuntimeError):  # a NUL, a lone surrogate, a path the system refuses
        raise EngineError("checkout is not a usable path") from None


def _text(value: str, name: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate
        raise EngineError(f"{name} is not valid text") from None
    if "\x00" in value:
        raise EngineError(f"{name} is not valid text")
    return value


def _rss_bytes() -> int:
    done = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, check=False)
    try:
        return int(done.stdout.decode().strip()) * 1024
    except ValueError:
        return 0


def _model_status(provider: EmbeddingProvider | Reranker) -> dict[str, Any]:
    out: dict[str, Any] = {"provider": provider.id}
    if isinstance(provider, LlamaEmbeddingProvider | LlamaReranker):
        server = provider.server
        out.update(installed=provider.installed(), loaded=server.running, pid=server.pid, rss_bytes=server.rss(),
                   peak_rss_bytes=server.peak_rss_bytes, loads=server.loads, unloads=server.unloads,
                   last_load_ms=round(server.last_load_ms), idle_seconds=server.idle_seconds)  # fmt: skip
    return out


def create_app(settings: Settings | None = None, database: Database | None = None,
               embedder: EmbeddingProvider | None = None, reranker: Reranker | None = None) -> FastAPI:  # fmt: skip
    settings = settings or Settings()
    token = settings.token()
    state: dict[str, Any] = {}
    repository = GitRepository()
    # One index update at a time: two requests must not chunk the same new file twice.
    index_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        db = database or Database(settings.conninfo())
        db.migrate(settings.sql_dir)
        state["db"] = db
        state["writer"] = PostgresIndexWriter(db)
        own = None
        if embedder is None:
            own = LlamaEmbeddingProvider(settings.config_dir, idle_seconds=settings.model_idle_seconds,
                                         track_pid=True)  # fmt: skip
        provider: EmbeddingProvider = embedder or own  # type: ignore[assignment]
        state["embedder"] = provider
        # Loads on the first question that asks for it (`rerank`, on unless the preset is `fast`), never before.
        own_reranker = None
        if reranker is None:
            own_reranker = LlamaReranker(settings.config_dir, idle_seconds=settings.model_idle_seconds,
                                         track_pid=True)  # fmt: skip
        state["reranker"] = reranker or own_reranker
        state["vectors"] = VectorIndexer(provider, state["writer"])
        app.state.vectors = state["vectors"]
        retrievers: dict[str, Retriever] = {"fulltext": FulltextRetriever(db), "exact": ExactRetriever(db),
                                            "semantic": SemanticRetriever(db, provider),
                                            "graph": GraphRetriever(db, file_notes)}  # fmt: skip
        state["retrievers"] = retrievers
        state["graph_source"] = GraphifySource()
        state["notes"] = DecisionNotes(db)
        state["note_store"] = PostgresNoteStore(db)
        state["sections"] = SectionNeighbours(db)
        yield
        if own is not None:
            own.close()
        if own_reranker is not None:
            own_reranker.close()
        if database is None:
            db.close()

    app = FastAPI(title="memory-engine", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)  # fmt: skip

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # A browser page must never reach a local service: anything carrying an Origin is refused.
        if "origin" in request.headers:
            return JSONResponse({"error": "requests with an Origin header are refused"}, status_code=403)
        if request.url.path != "/health":
            given = request.headers.get("authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return JSONResponse({"error": "missing or wrong token"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(EngineError)
    async def engine_error(_: Request, exc: EngineError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Never the value that was sent: a note that fails validation may hold a secret.
        detail = [{"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()]
        text = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in detail)
        return JSONResponse({"error": f"invalid request: {text}", "detail": detail}, status_code=422)

    @app.exception_handler(Exception)
    async def any_error(_: Request, exc: Exception) -> JSONResponse:
        code, text = error_reply(exc)
        return JSONResponse({"error": text}, status_code=code)

    @app.get("/health")
    def health() -> JSONResponse:
        try:
            ok = pg_status.ping(state["db"])
        except Exception:
            ok = False
        body = {"status": "ok" if ok else "degraded", "db": ok, "version": __version__, "pid": os.getpid()}
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.post("/search")
    def post_search(req: SearchRequest) -> dict[str, Any]:
        root = _root(req.checkout)
        _text(req.query, "query")
        _text(req.in_ or "", "in")
        try:
            config = with_options(preset(req.preset), history=req.history, in_=req.in_,
                                  token_budget=req.budget, rerank=req.rerank, detail=req.detail)  # fmt: skip
        except ValueError as exc:
            raise EngineError(str(exc)) from exc
        project = project_config.load(root)
        with index_lock:
            checkout, report = indexing.sync(root, project, MarkdownSource(), state["writer"])
            started = time.perf_counter()
            built, no_graph = indexing.sync_graph(checkout, project, state["graph_source"], state["writer"])
            indexing.sync_decisions(checkout, project, DecisionsMdSource(), state["writer"])
            commit = (state["writer"].graph_commit(checkout) or "") if built else ""
            report = replace(report, graph=built, graph_commit=commit,
                             ms=report.ms + (time.perf_counter() - started) * 1000)  # fmt: skip
        retrievers, unavailable = state["retrievers"], UNAVAILABLE
        if no_graph:
            retrievers = {name: r for name, r in retrievers.items() if name != "graph"}
            unavailable = {**UNAVAILABLE, "graph": no_graph}
        partial = {}
        if config.legs["semantic"].on:
            note = state["vectors"].ensure(checkout)
            if note:
                partial["semantic"] = note
        scope = Scope(checkout, history=config.history, path_prefix=config.in_)
        answer = search(req.query, scope, config, retrievers, unavailable, report, partial, state["notes"],
                        state["reranker"], state["note_store"], repository, CheckoutCode(project.never),
                        state["sections"])
        pg_status.log_query(state["db"], checkout, config.to_json(), answer,
                            usage_stats.label(req.session), usage_stats.label(req.client))  # fmt: skip
        return asdict(answer)

    @app.post("/notes")
    def post_notes(req: RememberRequest) -> dict[str, Any]:
        root = _root(req.checkout)
        # Refused before anything else runs: a note that is not kept touches neither git nor the database.
        session_notes.check(req.text.strip(), req.task.strip(), [f.strip() for f in req.files if f.strip()])
        project = project_config.load(root)
        checkout = state["writer"].register(root, MarkdownSource().head(root), project)
        note = session_notes.remember(state["note_store"], repository, checkout, req.text, req.task, req.files,
                                      req.pin, days=settings.note_days)  # fmt: skip
        return {**asdict(note), "said": _remembered(note)}

    @app.get("/notes")
    def get_notes(checkout: str) -> dict[str, Any]:
        root = _root(checkout)
        found = state["note_store"].listing(project_config.load(root).name)
        return {"notes": [asdict(note) for note in found]}

    @app.delete("/notes/{note_id}")
    def delete_note(note_id: int, checkout: str) -> JSONResponse:
        project = project_config.load(_root(checkout)).name
        deleted = state["note_store"].delete(note_id, project)
        if deleted is None:
            return JSONResponse({"error": f"no note {note_id}"}, status_code=404)
        if not deleted:
            text = f"note {note_id} belongs to another project, not to {project}; nothing was deleted"
            return JSONResponse({"error": text}, status_code=403)
        return JSONResponse({"deleted": note_id})

    @app.post("/status")
    def post_status(req: StatusRequest) -> dict[str, Any]:
        root = _root(req.checkout) if req.checkout else None
        # Lazy expiry: a status call, like a write, clears the notes that have expired.
        state["note_store"].purge()
        embedding = _model_status(state["embedder"])
        reranking = _model_status(state["reranker"])
        available, not_available = sorted(state["retrievers"]), dict(UNAVAILABLE)
        if not embedding.get("installed", True):
            available.remove("semantic")
            not_available["semantic"] = "no embedding model installed; run `mem setup`"
        if reranking.get("installed", True):
            del not_available["rerank"]
        else:
            not_available["rerank"] = "no reranker installed; run `mem setup`"
        overview = pg_status.overview(state["db"], root, state["embedder"].id)
        graph = (overview["checkout"] or {}).get("graph")
        if graph:
            # Against the commit checked out now, not the one seen at the last search.
            graph["head"] = repository.commit(root or "")
            graph["stale"] = commits_differ(graph["built_at_commit"], graph["head"])
            del not_available["graph"]
        else:
            available.remove("graph")
        return {
            "service": {"version": __version__, "pid": os.getpid(), "rss_bytes": _rss_bytes(),
                        "listen": f"{HOST}:{settings.port}"},
            "legs": {"available": available, "not_available": not_available},
            "embedding": embedding,
            "reranker": reranking,
            **overview,
        }  # fmt: skip

    @app.post("/stats")
    def post_stats(req: StatsRequest) -> dict[str, Any]:
        session = usage_stats.label(req.session)
        scope = req.scope or ("session" if session else "project")
        if scope == "session" and session is None:
            raise EngineError("scope session needs a session; ask for scope project (with a checkout) or all")
        name = project_config.load(_root(req.checkout)).name if req.checkout and scope != "all" else None
        if scope == "project" and name is None:
            raise EngineError("scope project needs a checkout; scope all counts every project")
        db, only = state["db"], session if scope == "session" else None
        since = usage_stats.since(req.period, time.time())
        if name is None:
            projects = pg_stats.by_project(db, only, since)
            total = pg_stats.usage(db, None, only, since)
        else:
            # A project nothing was asked about yet has no row: 0 matches no project.
            total = pg_stats.usage(db, pg_stats.project_id(db, name) or 0, only, since)
            projects = [(name, total)] if total.queries else []
        where = "all projects" if scope == "all" else f"project {name}" if name else ""
        return {
            "scope": scope,
            "period": req.period,
            "project": name,
            "usage": asdict(total),
            "projects": [{"name": project, **asdict(usage)} for project, usage in projects],
            "text": usage_stats.render(total, where, req.period, session=scope == "session"),
        }

    # The tools are the routes above: the text the CLI prints for a search, the status as JSON.
    mcp.mount(app, [
        mcp.Tool(**mcp.SEARCH, arguments=SearchRequest, run=lambda req: str(post_search(req)["text"])),
        mcp.Tool(**mcp.STATUS, arguments=StatusRequest,
                 run=lambda req: json.dumps(post_status(req), ensure_ascii=False, indent=2)),
        mcp.Tool(**mcp.REMEMBER, arguments=RememberRequest, run=lambda req: str(post_notes(req)["said"])),
        mcp.Tool(**mcp.STATS, arguments=StatsRequest, run=lambda req: str(post_stats(req)["text"])),
    ], lambda exc: error_reply(exc)[1])  # fmt: skip
    return app


def main() -> None:
    import uvicorn

    settings = Settings()
    uvicorn.run(create_app(settings), host=HOST, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
