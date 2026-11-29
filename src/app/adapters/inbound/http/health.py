from collections.abc import Mapping
from typing import Protocol

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


class ReadinessProbe(Protocol):
    """Report the availability of each configured dependency."""

    async def status(self) -> Mapping[str, str]:
        """Return `ok` or `unavailable` for every dependency by name."""
        ...


router = APIRouter(tags=["health"], route_class=DishkaRoute)


@router.get("/live")
async def live() -> dict[str, str]:
    """Report that the HTTP process is alive without checking dependencies."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(readiness: FromDishka[ReadinessProbe]) -> JSONResponse:
    """Return 503 while any configured dependency is unavailable."""
    dependencies = await readiness.status()
    available = all(status == "ok" for status in dependencies.values())
    return JSONResponse(
        status_code=200 if available else 503,
        content={
            "status": "ok" if available else "unavailable",
            "dependencies": dict(dependencies),
        },
    )


@router.get("/metrics", include_in_schema=False)
async def metrics(readiness: FromDishka[ReadinessProbe]) -> Response:
    """Serve Prometheus metrics, refreshing the dependency availability gauge first."""
    await readiness.status()
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
