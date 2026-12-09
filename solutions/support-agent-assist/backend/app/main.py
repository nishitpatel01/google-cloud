"""FastAPI application factory with CORS, SecurityMiddleware, API router, and SPA serving."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import AppServices, build_api_router
from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.security import SecurityMiddleware
from app.engines.adaptive_coach_agent import AdaptiveCoachEngine
from app.engines.adk_support_engine import ADKOmnichannelSupportEngine
from app.engines.handoff_broker import HandoffBroker
from app.engines.kb_retriever import HybridKBRetriever
from app.engines.single_shot_bot import SingleShotSupportBaselineEngine
from app.engines.vision_triage import VisionTriageEngine
from app.ingestion.dataset_ingestor import BYOKBIngestor
from app.packs.loader import PackRegistry


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    origins = cfg.cors_origin_list()

    clients = GCPClientPool(cfg)
    registry = PackRegistry(cfg.packs_dir)
    retriever = HybridKBRetriever(cfg, clients)
    vision = VisionTriageEngine(cfg, clients)
    broker = HandoffBroker(cfg, clients)
    adk_engine = ADKOmnichannelSupportEngine(cfg, clients, retriever, vision, broker)
    baseline_engine = SingleShotSupportBaselineEngine(cfg, clients)
    coach_engine = AdaptiveCoachEngine(cfg, clients)
    ingestor = BYOKBIngestor(cfg, clients)

    services = AppServices(
        settings=cfg,
        registry=registry,
        clients=clients,
        retriever=retriever,
        vision=vision,
        broker=broker,
        adk_engine=adk_engine,
        baseline_engine=baseline_engine,
        coach_engine=coach_engine,
        ingestor=ingestor,
    )

    app = FastAPI(
        title="ACC-03 Omnichannel Support Deflection, Live Agent Assist & SOP Mastery Coach",
        version=cfg.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.services = services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Goog-IAP-JWT-Assertion"],
    )
    app.add_middleware(SecurityMiddleware, settings=cfg)
    app.include_router(build_api_router(services))

    dist_dir = cfg.frontend_dist_dir
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        index_html = dist_dir / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            if index_html.is_file():
                return FileResponse(index_html)
            raise HTTPException(status_code=404, detail="Frontend bundle not built")

    return app


app = create_app()
