"""
SteerPlane API — Telemetry Router

Endpoint for batch telemetry ingestion.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..db.database import get_db
from ..security import RunAuthContext, resolve_run_auth
from ..services.run_service import RunEnded, RunService
from ..schemas import LogStepRequest, StatusResponse

router = APIRouter(tags=["telemetry"])


class TelemetryEvent(LogStepRequest):
    """One step, with the same limits on its numbers as /runs/step."""


class BatchTelemetryRequest(BaseModel):
    events: list[TelemetryEvent]


@router.post("/telemetry", response_model=StatusResponse)
def ingest_telemetry(
    req: BatchTelemetryRequest,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Batch ingest telemetry events."""
    service = RunService(db)

    # Checked before anything is saved, so a bad event never leaves half a batch.
    runs = {}
    for run_id in {event.run_id for event in req.events}:
        run = service.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
        if settings.REQUIRE_RUN_AUTH and not auth.can_write_run(run):
            raise HTTPException(status_code=403, detail=f"Not authorized for run {run_id}")
        runs[run_id] = run

    refused = []
    for event in req.events:
        try:
            service.log_step(
                run_id=event.run_id,
                step_number=event.step_number,
                action=event.action,
                tokens=event.tokens,
                cost_usd=event.cost_usd,
                latency_ms=event.latency_ms,
                status=event.status,
                error=event.error,
                metadata=event.metadata,
            )
        except RunEnded as exc:
            refused.append(str(exc))
    if refused:
        raise HTTPException(
            status_code=409,
            detail=f"{len(refused)} of {len(req.events)} events refused. {refused[0]}",
        )
    stopped = next((r for r in runs.values() if r.status == "terminated"), None)
    if stopped is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Run {stopped.id} was terminated: {stopped.error or 'no reason given'}",
        )

    return StatusResponse(status="ok", message=f"{len(req.events)} events ingested")
