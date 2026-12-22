from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.errors import DomainError
from app.routes import accounts, shop

app = FastAPI(title="Twiggy Commerce API")
app.include_router(accounts.router)
app.include_router(shop.router)


@app.exception_handler(DomainError)
def show_domain_error(request: Request, error: DomainError) -> JSONResponse:
    return JSONResponse({"error": error.as_dict()}, status_code=error.status)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}
