"""
SteerPlane API — Runs Router

Endpoints for managing agent runs and steps.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db.database import get_db
from ..security import RunAuthContext, resolve_run_auth
from ..services.run_service import RunEnded, RunService
from ..schemas import (
    StartRunRequest,
    LogStepRequest,
    EndRunRequest,
    RunResponse,
    RunDetailResponse,
    RunListResponse,
    StatusResponse,
)

router = APIRouter(tags=["runs"])


def _authorize_write(run, auth: RunAuthContext) -> None:
    """403 if the caller may not write/read this run (no-op unless enforced)."""
    from ..config import settings

    if settings.REQUIRE_RUN_AUTH and not auth.can_write_run(run):
        raise HTTPException(status_code=403, detail="Not authorized for this run")


@router.post("/runs/start", response_model=RunResponse)
def start_run(
    req: StartRunRequest,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Start a new governed agent run."""
    service = RunService(db)

    # Check if run already exists
    existing = service.get_run(req.run_id)
    if existing:
        raise HTTPException(status_code=409, detail=f"Run {req.run_id} already exists")

    run = service.create_run(
        run_id=req.run_id,
        agent_name=req.agent_name,
        max_cost_usd=req.max_cost_usd,
        max_steps=req.max_steps,
        api_key_id=auth.api_key_id,
    )
    return run


@router.post("/runs/step", response_model=StatusResponse)
def log_step(
    req: LogStepRequest,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Log an execution step for a run."""
    service = RunService(db)

    # Verify run exists
    run = service.get_run(req.run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {req.run_id} not found")
    _authorize_write(run, auth)

    try:
        service.log_step(
            run_id=req.run_id,
            step_number=req.step_number,
            action=req.action,
            tokens=req.tokens,
            cost_usd=req.cost_usd,
            latency_ms=req.latency_ms,
            status=req.status,
            error=req.error,
            metadata=req.metadata,
        )
    except RunEnded as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # A run stopped from outside (the dashboard, `steerplane runs kill`) says so
    # on its next step: the step is recorded, and the package stops on the 409.
    if run.status == "terminated":
        raise HTTPException(
            status_code=409,
            detail=f"Run {req.run_id} was terminated: {run.error or 'no reason given'}",
        )
    return StatusResponse(status="ok", message=f"Step {req.step_number} logged")


@router.post("/runs/end", response_model=RunResponse)
def end_run(
    req: EndRunRequest,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Finalize a run."""
    service = RunService(db)

    existing = service.get_run(req.run_id)
    if existing:
        _authorize_write(existing, auth)

    run = service.end_run(
        run_id=req.run_id,
        status=req.status,
        total_cost=req.total_cost,
        total_steps=req.total_steps,
        error=req.error,
        error_details=req.error_details,
    )
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {req.run_id} not found")

    return run


@router.get("/runs/{run_id}", response_model=RunDetailResponse)
def get_run(
    run_id: str,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Get full run details including all steps."""
    if run_id.startswith("gw_"):
        _close_idle_gateway_runs(db)
    service = RunService(db)
    run = service.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    _authorize_write(run, auth)
    return run


def _close_idle_gateway_runs(db: Session) -> None:
    """Gateway sessions that went quiet show as completed, not running forever."""
    from ..services.gateway_service import close_idle_gateway_runs

    try:
        close_idle_gateway_runs(db)
    except Exception:  # pragma: no cover - reading runs must never fail on the sweep
        db.rollback()


@router.get("/runs", response_model=RunListResponse)
def list_runs(
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """List all runs with pagination (scoped to the caller when auth is enforced)."""
    from ..config import settings

    _close_idle_gateway_runs(db)
    service = RunService(db)
    restricted = settings.REQUIRE_RUN_AUTH and not auth.is_admin
    runs, total = service.list_runs(
        limit=limit,
        offset=offset,
        owner_key_id=auth.api_key_id,
        restricted=restricted,
    )
    return RunListResponse(
        runs=runs,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/sdk/policy")
def sdk_policy(
    db: Session = Depends(get_db),
    auth: RunAuthContext = Depends(resolve_run_auth),
):
    """Active policies for SDK runs.

    The SDK fetches these when a run starts and checks every action against each
    policy on its own, the same way ``POST /policies/{id}/evaluate`` does. Policies
    are server-wide: every key and every run gets the same active set.
    """
    from ..services.policy_service import PolicyService

    from ..services.policy_service import is_hook_policy

    policies, _total = PolicyService(db).list_policies(active_only=True, limit=500, offset=0)
    # Policies named after a coding agent ("claude-code...", "codex...", "coding-agents...")
    # are for that agent's hooks only.
    policies = [p for p in policies if not is_hook_policy(p)]
    return {
        "policies": [
            {
                "id": p.id,
                "name": p.name,
                "allowed_actions": p.allowed_actions or [],
                "denied_actions": p.denied_actions or [],
                "rate_limits": p.rate_limits or [],
                "require_approval": p.require_approval or [],
            }
            for p in policies
        ]
    }
