"""
SteerPlane SDK — API Client

HTTP client that communicates with the SteerPlane API server.
Handles run lifecycle: start → log steps → end.
"""

import logging
import time

import requests

from .config import get_config
from .utils import resolve_localhost

logger = logging.getLogger("steerplane")

# An API found unreachable is skipped for this long by every client in the
# process, so each new @guard run doesn't wait for it again (or warn again).
OFFLINE_RETRY_SEC = 30.0
_offline_until: dict[str, float] = {}


class SteerPlaneClient:
    """
    HTTP client for the SteerPlane API.

    Sends run events, step telemetry, and receives commands.
    Gracefully degrades if API is unavailable (SDK still works locally).
    """

    def __init__(self, api_url: str | None = None, api_key: str | None = None):
        config = get_config()
        self.api_url = (api_url or config.api_url).rstrip("/")
        self.api_key = api_key or config.api_key
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "User-Agent": "SteerPlane-SDK/1.2.3",
            }
        )
        if self.api_key:
            self.session.headers["Authorization"] = f"Bearer {self.api_key}"

        self._api_available = True
        self._base_url = self.api_url
        if time.monotonic() < _offline_until.get(self.api_url, 0.0):
            self._api_available = False
            return
        self._base_url, reachable = resolve_localhost(self.api_url)
        if not reachable:
            self._go_offline()

    def _go_offline(self) -> None:
        """Run on local guards only, and tell the user once per retry period."""
        self._api_available = False
        _offline_until[self.api_url] = time.monotonic() + OFFLINE_RETRY_SEC
        logger.warning(
            f"[WARN] SteerPlane API not reachable at {self.api_url}. "
            f"Running in offline mode (guards still active, no dashboard data)."
        )

    def _request(self, method: str, path: str, **kwargs) -> dict | None:
        """Make an HTTP request to the API. Returns None if API unavailable."""
        if not self._api_available:
            return None

        # Statuses that mean "nothing here" for this call rather than a failure.
        quiet_statuses = kwargs.pop("quiet_statuses", ())
        url = f"{self._base_url}{path}"
        try:
            response = self.session.request(method, url, timeout=5, **kwargs)
            response.raise_for_status()
            return response.json()
        except (requests.ConnectionError, requests.Timeout):
            # A hung or unreachable API degrades the client *once* — otherwise
            # every subsequent step would pay the full timeout again and stall
            # the agent. Guards keep running locally; alert mode (which checks
            # is_connected) fails closed and terminates.
            self._go_offline()
            return None
        except requests.HTTPError as e:
            # 409 on a step means the run was ended from outside (for example
            # `steerplane runs kill`). Tell the caller instead of hiding it.
            resp = e.response
            if resp is not None and resp.status_code == 409 and path == "/runs/step":
                try:
                    detail = resp.json().get("detail")
                except ValueError:
                    detail = None
                return {"terminated": True, "detail": detail or "Run terminated"}
            if resp is not None and resp.status_code in quiet_statuses:
                return None
            logger.warning(f"[WARN] API request failed: {e}")
            return None
        except requests.RequestException as e:
            logger.warning(f"[WARN] API request failed: {e}")
            return None

    def start_run(
        self,
        run_id: str,
        agent_name: str,
        max_cost_usd: float = 0,
        max_steps: int = 0,
    ) -> dict | None:
        """Register a new run with the API."""
        return self._request(
            "POST",
            "/runs/start",
            json={
                "run_id": run_id,
                "agent_name": agent_name,
                "max_cost_usd": max_cost_usd,
                "max_steps": max_steps,
            },
        )

    def log_step(
        self,
        run_id: str,
        step_number: int,
        action: str,
        tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        status: str = "completed",
        error: str | None = None,
        metadata: dict | None = None,
    ) -> dict | None:
        """Log a step event to the API."""
        return self._request(
            "POST",
            "/runs/step",
            json={
                "run_id": run_id,
                "step_number": step_number,
                "action": action,
                "tokens": tokens,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
                "status": status,
                "error": error,
                "metadata": metadata or {},
            },
        )

    def end_run(
        self,
        run_id: str,
        status: str = "completed",
        total_cost: float = 0.0,
        total_steps: int = 0,
        error: str | None = None,
        error_details: dict | None = None,
    ) -> dict | None:
        """Finalize a run with detailed error context."""
        payload = {
            "run_id": run_id,
            "status": status,
            "total_cost": total_cost,
            "total_steps": total_steps,
            "error": error,
        }
        if error_details:
            payload["error_details"] = error_details
        return self._request("POST", "/runs/end", json=payload)

    def get_run(self, run_id: str) -> dict | None:
        """Fetch run details."""
        return self._request("GET", f"/runs/{run_id}")

    def list_runs(self, limit: int = 50, offset: int = 0) -> dict | None:
        """List recent runs."""
        return self._request("GET", f"/runs?limit={limit}&offset={offset}")

    def request_approval(
        self,
        *,
        run_id: str,
        agent_name: str,
        approval_type: str,
        current_value: float,
        limit_value: float,
        unit: str,
        message: str,
        timeout_sec: int,
        scope: str = "sdk",
        session_id: str | None = None,
        api_key_id: str | None = None,
        channels: list[str] | None = None,
        alert_email: str | None = None,
        alert_webhook_url: str | None = None,
        metadata: dict | None = None,
    ) -> dict | None:
        """Create or fetch a pending approval request."""
        return self._request(
            "POST",
            "/approvals/request",
            json={
                "run_id": run_id,
                "agent_name": agent_name,
                "approval_type": approval_type,
                "current_value": current_value,
                "limit_value": limit_value,
                "unit": unit,
                "message": message,
                "timeout_sec": timeout_sec,
                "scope": scope,
                "session_id": session_id,
                "api_key_id": api_key_id,
                "channels": channels or [],
                "alert_email": alert_email,
                "alert_webhook_url": alert_webhook_url,
                "metadata": metadata or {},
            },
        )

    def get_policies(self) -> list[dict] | None:
        """Active server policies (dashboard / REST), or None if unavailable.

        An older API without ``/sdk/policy`` answers 404: that is not an error
        here, it just means there are no server policies to apply.
        """
        data = self._request("GET", "/sdk/policy", quiet_statuses=(404,))
        if not isinstance(data, dict):
            return None
        policies = data.get("policies")
        return policies if isinstance(policies, list) else None

    def get_approval(self, approval_id: str) -> dict | None:
        """Fetch a pending or resolved approval request."""
        return self._request("GET", f"/approvals/{approval_id}")

    @property
    def is_connected(self) -> bool:
        """Check if API is reachable."""
        return self._api_available
