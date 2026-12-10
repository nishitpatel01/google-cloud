"""FastAPI application factory with strict CSP, CORS, Cloud IAP, API router & SPA serving."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import AppServices, build_api_router
from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.security import SecurityMiddleware
from app.engines.adk_adjudicator import ADKMultimodalAdjudicator
from app.engines.hitl_broker import HITLDecisionBroker
from app.engines.replay import ReplayStore
from app.engines.sft_exporter import ActiveLearningSFTExporter
from app.engines.single_shot_reviewer import SingleShotPacketReviewer
from app.ingestion.packet_ingestor import BYOPacketAndPolicyIngestor
from app.packs.loader import PackRegistry


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    origins = cfg.cors_origin_list()

    clients = GCPClientPool(cfg)
    registry = PackRegistry(cfg.packs_dir)
    sft_exporter = ActiveLearningSFTExporter(settings=cfg, clients=clients)
    hitl_broker = HITLDecisionBroker(settings=cfg, clients=clients, sft_exporter=sft_exporter)
    adk_engine = ADKMultimodalAdjudicator(settings=cfg, registry=registry, clients=clients)
    baseline_engine = SingleShotPacketReviewer(settings=cfg, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=cfg, registry=registry)
    ingestor = BYOPacketAndPolicyIngestor(settings=cfg, clients=clients)

    services = AppServices(
        settings=cfg,
        registry=registry,
        clients=clients,
        adk_engine=adk_engine,
        baseline_engine=baseline_engine,
        hitl_broker=hitl_broker,
        sft_exporter=sft_exporter,
        replay_store=replay_store,
        ingestor=ingestor,
    )

    app = FastAPI(
        title="ACC-01 Multimodal Packet, Claim & Policy Adjudication Accelerator",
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
