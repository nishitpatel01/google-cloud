"""FastAPI application factory with strict CSP, Permissions-Policy, CORS, Cloud IAP, REST/SSE & SPA."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import AppServices, build_api_router
from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.security import SecurityMiddleware
from app.engines.adk_fleet_optimizer import ADKFleetOptimizer
from app.engines.dispatch_broker import DispatchPublishBroker
from app.engines.maps_client import MapsGroundingClient
from app.engines.policy_retriever import PolicyRetriever
from app.engines.replay import ReplayStore
from app.engines.single_shot_planner import SingleShotRoutePlanner
from app.ingestion.fleet_ingestor import BYOFleetIngestor
from app.packs.loader import PackRegistry


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    origins = cfg.cors_origin_list()

    clients = GCPClientPool(cfg)
    registry = PackRegistry(cfg.packs_dir)
    maps_client = MapsGroundingClient(settings=cfg, clients=clients)
    retriever = PolicyRetriever(settings=cfg, registry=registry, clients=clients)
    adk_engine = ADKFleetOptimizer(
        settings=cfg,
        registry=registry,
        clients=clients,
        maps_client=maps_client,
        retriever=retriever,
    )
    baseline_engine = SingleShotRoutePlanner(settings=cfg, registry=registry, clients=clients)
    broker = DispatchPublishBroker(settings=cfg, registry=registry, clients=clients)
    replay_store = ReplayStore(settings=cfg, registry=registry)
    ingestor = BYOFleetIngestor(settings=cfg, registry=registry, clients=clients)

    services = AppServices(
        settings=cfg,
        registry=registry,
        clients=clients,
        maps_client=maps_client,
        retriever=retriever,
        adk_engine=adk_engine,
        baseline_engine=baseline_engine,
        broker=broker,
        replay_store=replay_store,
        ingestor=ingestor,
    )

    app = FastAPI(
        title="STR-07 Grounded Fleet, Home-Health & Field-Visit Optimizer",
        version=cfg.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.services = services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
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
                raise HTTPException(status_code=404, detail="Endpoint not found")
            if index_html.is_file():
                return FileResponse(index_html)
            raise HTTPException(status_code=404, detail="Frontend bundle not built")

    return app


app = create_app()
