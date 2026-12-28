"""Use the same FastAPI endpoints as the demo API, inside the current request.

The ASGI transport keeps fictional profiles request-scoped and avoids a network
round trip back to the hosting service. No browser cookies are forwarded.
"""
import httpx
from fastapi import FastAPI

from app.api.mock_routes import router

mock_api = FastAPI()
mock_api.include_router(router, prefix="/api")


async def read_mock(system: str, pan: str) -> dict | None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_api), base_url="http://demo.internal"
    ) as client:
        response = await client.get(f"/api/mock/{system}/{pan}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
