from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.errors import DomainError
from app.mcp_server import mcp, mcp_app
from app.routes import accounts, genie, shop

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


# Last, because it catches every path the routes above did not match. It serves /mcp.
app.mount("/", mcp_app)
