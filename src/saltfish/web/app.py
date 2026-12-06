"""FastAPI application factory with single-port Vue SPA hosting and startup backfill."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from saltfish.config import load_config
from saltfish.db import Database
from saltfish.web.routers import accounts, auth, deals, risk, runs, settings, tasks
from saltfish.web.scan_runner import ScanRunner

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]


def create_app(root_dir: Path | None = None, *, dist_dir: Path | None = None) -> FastAPI:
    resolved_root = (root_dir or _DEFAULT_ROOT).resolve()
    resolved_dist = (dist_dir or (resolved_root / "web-ui" / "dist")).resolve()

    app = FastAPI(title="Saltfish Local Portal & Admin", docs_url=None, redoc_url=None)
    app.state.root_dir = resolved_root
    app.state.scan_runner = ScanRunner(resolved_root)

    # Ensure DB schema migration and best-effort script backfill on startup
    try:
        cfg = load_config(resolved_root / "config.yaml", root_dir=resolved_root)
        db = Database(cfg.storage.db_path)
        db.backfill_scripts_from_decisions(resolved_root / "data" / "decisions")
    except Exception:
        pass

    app.include_router(auth.router)
    app.include_router(deals.router)
    app.include_router(tasks.router)
    app.include_router(accounts.router)
    app.include_router(risk.router)
    app.include_router(runs.router)
    app.include_router(settings.router)

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API endpoint not found")

        index_html = resolved_dist / "index.html"
        if resolved_dist.is_dir() and full_path:
            candidate = (resolved_dist / full_path).resolve()
            if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                return FileResponse(candidate)
        if index_html.is_file():
            return FileResponse(index_html)

        return JSONResponse(
            {
                "service": "saltfish-web",
                "spa_built": False,
                "hint": "请先在 web-ui 目录执行 npm run build 生成前端静态产物，或通过 Vite 开发服务器访问。",
            }
        )

    return app
