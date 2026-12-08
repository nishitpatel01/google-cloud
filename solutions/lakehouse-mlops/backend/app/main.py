"""FastAPI entrypoint, security middleware & safe SPA static mounting for ACC-02."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.routes import build_router
from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.security import SecurityMiddleware
from app.engines.adk_analyst_loop import ADKAnalystLoopEngine
from app.engines.bqml_explain import BQMLExplainEngine
from app.engines.drift_ct_runner import DriftCTRunner
from app.engines.safe_bq_runner import SafeBigQueryRunner
from app.engines.schema_introspector import SchemaIntrospector
from app.engines.single_shot_baseline import SingleShotSQLBaselineEngine
from app.packs.loader import PackRegistry


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    app = FastAPI(
        title="ACC-02 Self-Correcting Agentic Lakehouse, BI & MLOps CT",
        version=cfg.app_version,
        docs_url=None if cfg.gcp_env == "prod" else "/api/docs",
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )
    app.add_middleware(SecurityMiddleware, settings=cfg)

    clients = GCPClientPool(cfg)
    packs = PackRegistry(cfg.packs_dir)
    introspector = SchemaIntrospector(cfg, clients)
    bq_runner = SafeBigQueryRunner(cfg, clients)
    loop_engine = ADKAnalystLoopEngine(cfg, clients, introspector, bq_runner)
    baseline_engine = SingleShotSQLBaselineEngine(cfg, clients, introspector, bq_runner)
    bqml_engine = BQMLExplainEngine(cfg, clients, packs)
    drift_runner = DriftCTRunner(cfg, clients, packs)

    router = build_router(
        settings=cfg,
        clients=clients,
        packs=packs,
        introspector=introspector,
        bq_runner=bq_runner,
        loop_engine=loop_engine,
        baseline_engine=baseline_engine,
        bqml_engine=bqml_engine,
        drift_runner=drift_runner,
    )
    app.include_router(router)

    # Mount compiled React 19 SPA safely when frontend/dist exists (no path traversal)
    dist_dir = (cfg.solution_root / "frontend" / "dist").resolve()
    if dist_dir.exists() and (dist_dir / "index.html").exists():

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = (dist_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and dist_dir in candidate.parents
            ):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app


app = create_app()
