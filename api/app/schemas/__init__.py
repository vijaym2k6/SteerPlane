"""
SteerPlane API — Pydantic Schemas

Request and response schemas for the API endpoints.
"""

from pydantic import BaseModel, Field, field_validator
from datetime import datetime
from typing import Annotated, Optional


# ──────────────── Request Schemas ────────────────


# What the database columns hold: whole numbers up to 2^31 - 1, names up to 200
# characters, run IDs up to 50. NaN and infinity would make every later total
# meaningless, and a negative number would lower a total that limits rely on.
MAX_COUNT = 2_000_000_000
MAX_USD = 1_000_000_000.0

RunId = Annotated[str, Field(min_length=1, max_length=50)]
Count = Annotated[int, Field(ge=0, le=MAX_COUNT)]
Usd = Annotated[float, Field(ge=0, le=MAX_USD, allow_inf_nan=False)]


class StartRunRequest(BaseModel):
    run_id: RunId = Field(..., description="Unique run identifier")
    agent_name: str = Field(default="default_agent", description="Agent name")
    max_cost_usd: Usd = Field(default=50.0, description="Maximum cost limit")
    max_steps: Count = Field(default=200, description="Maximum step limit")


class LogStepRequest(BaseModel):
    run_id: str = Field(..., description="Run ID this step belongs to")
    step_number: Count = Field(..., description="Step sequence number")
    action: str = Field(..., description="Action name (e.g., search_web)")
    tokens: Count = Field(default=0, description="Total tokens used")
    cost_usd: Usd = Field(default=0.0, description="Cost in USD")
    latency_ms: float = Field(
        default=0.0, allow_inf_nan=False, description="Latency in milliseconds"
    )
    status: str = Field(default="completed", description="Step status")
    error: Optional[str] = Field(default=None, description="Error message if failed")
    metadata: dict = Field(default_factory=dict, description="Additional metadata")


class EndRunRequest(BaseModel):
    run_id: str = Field(..., description="Run ID to end")
    status: str = Field(default="completed", description="Final run status")
    total_cost: Optional[Usd] = Field(
        default=None, description="Total run cost. Omit to keep the total recorded from steps."
    )
    total_steps: Optional[Count] = Field(
        default=None, description="Total steps executed. Omit to keep the recorded count."
    )
    error: Optional[str] = Field(default=None, description="Error if failed/terminated")
    error_details: Optional[dict] = Field(
        default=None,
        description="Structured error context: {error_type, blocked_action, rule_matched, reason, ...}",
    )


# ──────────────── Response Schemas ────────────────


class StepResponse(BaseModel):
    id: str
    run_id: str
    step_number: int
    action: str
    tokens: int
    cost_usd: float
    latency_ms: float
    status: str
    error: Optional[str] = None
    metadata_json: Optional[dict] = None
    timestamp: datetime

    class Config:
        from_attributes = True


class RunResponse(BaseModel):
    id: str
    agent_name: str
    status: str
    start_time: datetime
    end_time: Optional[datetime] = None
    total_cost: float
    total_steps: int
    total_tokens: int
    max_cost_usd: float
    max_steps_limit: int
    error: Optional[str] = None
    error_details: Optional[dict] = None

    @field_validator("error_details", mode="before")
    @classmethod
    def parse_error_details(cls, v):
        if isinstance(v, str):
            import json

            try:
                return json.loads(v)
            except (json.JSONDecodeError, TypeError):
                return None
        return v

    class Config:
        from_attributes = True


class RunDetailResponse(RunResponse):
    steps: list[StepResponse] = []


class RunListResponse(BaseModel):
    runs: list[RunResponse]
    total: int
    limit: int
    offset: int


class StatusResponse(BaseModel):
    status: str
    message: str = ""
