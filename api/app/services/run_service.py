"""
SteerPlane API — Run Service

Business logic layer for run and step management.
"""

from sqlalchemy.orm import Session
from sqlalchemy import case, func, update
from datetime import datetime, timedelta, timezone
from typing import Optional

from ..models.run import Run
from ..models.step import Step

ENDED = ("completed", "failed", "terminated")
NAME_MAX = 200  # the agent_name and action columns
# How long after the end a model reply that was still streaming may report in.
LATE_REPLY_MINUTES = 15


class RunEnded(Exception):
    """A new step was reported for a run that is over."""


def _add(column, amount):
    return func.coalesce(column, 0) + amount


def _raise_to(column, value):
    """Set a column to a value, but never below what it holds."""
    held = func.coalesce(column, 0)
    return case((held < value, value), else_=held)


class RunService:
    """Service layer for run operations."""

    def __init__(self, db: Session):
        self.db = db

    def create_run(
        self,
        run_id: str,
        agent_name: str = "default_agent",
        max_cost_usd: float = 50.0,
        max_steps: int = 200,
        api_key_id: Optional[str] = None,
    ) -> Run:
        """Create a new run, optionally owned by an API key for data-plane scoping."""
        run = Run(
            id=run_id,
            agent_name=agent_name[:NAME_MAX],
            status="running",
            start_time=datetime.now(timezone.utc),
            max_cost_usd=max_cost_usd,
            max_steps_limit=max_steps,
            api_key_id=api_key_id,
        )
        self.db.add(run)
        self.db.commit()
        self.db.refresh(run)
        return run

    def log_step(
        self,
        run_id: str,
        step_number: int,
        action: str,
        tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        status: str = "completed",
        error: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> Step:
        """Log a step for a run and add it to the run's totals.

        Raises RunEnded for a new step on a run that completed or failed. A
        terminated run still records the step, because its program spent the
        money before it heard; the caller then tells it to stop.
        """
        run = self.db.query(Run).filter(Run.id == run_id).first()
        counted = False
        if run is not None and run.status in ENDED:
            counted = self._already_counted(run, step_number)
            if (
                not counted
                and run.status != "terminated"
                and not self._late_reply(run, action, metadata)
            ):
                raise RunEnded(
                    f"Run {run_id} is {run.status} and takes no more steps. Start a new run."
                )

        step = Step(
            run_id=run_id,
            step_number=step_number,
            action=action[:NAME_MAX],
            tokens=tokens,
            cost_usd=cost_usd,
            latency_ms=max(0.0, latency_ms),  # a clock can be set back mid-step
            status=status,
            error=error,
            metadata_json=metadata,
            timestamp=datetime.now(timezone.utc),
        )
        self.db.add(step)
        self.db.flush()

        if run is not None:
            if counted:
                # The totals sent with the end already include this step.
                spent = (
                    self.db.query(func.coalesce(func.sum(Step.cost_usd), 0.0))
                    .filter(Step.run_id == run_id)
                    .scalar()
                )
                cost = _raise_to(Run.total_cost, float(spent or 0.0))
            else:
                cost = _add(Run.total_cost, cost_usd)
            # Added in the database, so steps sent at the same time all count.
            self.db.execute(
                update(Run)
                .where(Run.id == run_id)
                .values(
                    total_cost=cost,
                    total_tokens=_add(Run.total_tokens, tokens),
                    total_steps=_raise_to(Run.total_steps, step_number),
                )
                .execution_options(synchronize_session=False)
            )

        self.db.commit()
        self.db.refresh(step)
        return step

    def _already_counted(self, run: Run, step_number: int) -> bool:
        """A step the run's end already included, arriving after it.

        The npm package sends steps without waiting for an answer, so the last
        ones can reach the server after the run's end.
        """
        if step_number > (run.total_steps or 0):
            return False
        seen = (
            self.db.query(Step.id)
            .filter(Step.run_id == run.id, Step.step_number == step_number)
            .first()
        )
        return seen is None

    @staticmethod
    def _late_reply(run: Run, action: str, metadata: Optional[dict]) -> bool:
        """What the package reports when a reply was still streaming at the end.

        An agent that returns a stream ends its run before the last words of the
        reply. That reply is paid for, so it still counts.
        """
        if not isinstance(metadata, dict) or metadata.get("source") != "auto":
            return False
        if not (action.startswith("llm:") or metadata.get("kind") == "tool_call_requested"):
            return False
        ended = run.end_time
        if ended is None:
            return False
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - ended <= timedelta(minutes=LATE_REPLY_MINUTES)

    def end_run(
        self,
        run_id: str,
        status: str = "completed",
        total_cost: Optional[float] = None,
        total_steps: Optional[int] = None,
        error: Optional[str] = None,
        error_details: Optional[dict] = None,
    ) -> Optional[Run]:
        """Finalize a run with optional structured error details.

        Totals left out keep what the steps added up to, and totals sent never
        lower it. A run that was stopped stays stopped: its program finishing
        afterwards does not turn the stop into a success.
        """
        import json

        run = self.db.query(Run).filter(Run.id == run_id).first()
        if not run:
            return None

        if total_cost is not None:
            run.total_cost = max(run.total_cost or 0.0, total_cost)
        if total_steps is not None:
            run.total_steps = max(run.total_steps or 0, total_steps)
        stopped = run.status == "terminated"
        if stopped:
            status = "terminated"
        else:
            run.status = status
            run.end_time = datetime.now(timezone.utc)
        # Why it was stopped stays; what the program says later only fills a gap.
        if error and not (stopped and run.error):
            run.error = error
        if error_details and not (stopped and run.error_details):
            run.error_details = json.dumps(error_details)

        self.db.commit()
        self.db.refresh(run)
        return run

    def get_run(self, run_id: str) -> Optional[Run]:
        """Get a run by ID with all steps."""
        return self.db.query(Run).filter(Run.id == run_id).first()

    def list_runs(
        self,
        limit: int = 50,
        offset: int = 0,
        owner_key_id: Optional[str] = None,
        restricted: bool = False,
    ) -> tuple[list[Run], int]:
        """List runs with pagination.

        When ``restricted`` is set (enforced mode, non-admin caller), results are
        scoped strictly to runs owned by ``owner_key_id``. NULL-owned
        (legacy/keyless) runs are visible to admin only, preventing cross-tenant
        leakage.
        """
        query = self.db.query(Run)
        count_query = self.db.query(func.count(Run.id))
        if restricted:
            visibility = Run.api_key_id == owner_key_id
            query = query.filter(visibility)
            count_query = count_query.filter(visibility)

        total = count_query.scalar()
        runs = query.order_by(Run.start_time.desc()).offset(offset).limit(limit).all()
        return runs, total
