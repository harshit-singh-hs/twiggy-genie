from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.errors import DomainError
from app.mcp_server import mcp, mcp_app
from app.routes import accounts, genie, shop
STATIC = Path(__file__).parent / "static"

# A mounted app's own startup code does not run, so the main app starts the MCP server.
app = FastAPI(title="Twiggy Commerce API", lifespan=lambda _: mcp.session_manager.run())
app.include_router(accounts.router)
app.include_router(shop.router)
app.include_router(genie.router)


@app.exception_handler(DomainError)
def show_domain_error(request: Request, error: DomainError) -> JSONResponse:
    return JSONResponse({"error": error.as_dict()}, status_code=error.status)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    # The page may only load scripts and styles from our own site.
    return FileResponse(STATIC / "index.html", headers={"Content-Security-Policy": "default-src 'self'"})


app.mount("/static", StaticFiles(directory=STATIC))

# Last, because it catches every path the routes above did not match. It serves /mcp.
app.mount("/", mcp_app)
