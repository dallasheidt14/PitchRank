"""Monid client for Reddit Pulse: run one paid endpoint within a spend cap, and read the wallet."""

import time

import requests

BASE_URL = "https://api.monid.ai/v1"
WEEKLY_CAP_USD = 0.25
FINAL_STATUSES = {"COMPLETED", "FAILED", "BLOCKED", "STOPPED", "TIMED_OUT"}
RUN_KEYS = {"status", "cost", "billing"}
MICRO = {"MICRO_DOLLAR": 1e-6, "CENT": 0.01, "DOLLAR": 1.0}
ERROR_CHARS = 200


class MonidError(Exception):
    pass


class MonidCapError(MonidError):
    pass


class MonidTimeout(MonidError):
    pass


class Monid:
    def __init__(
        self,
        api_key,
        cap_usd=WEEKLY_CAP_USD,
        session=None,
        poll_interval=5.0,
        poll_timeout=120.0,
        request_timeout=150,
        sleep=time.sleep,
        monotonic=time.monotonic,
    ):
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        self._session = session or requests.Session()
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
        self._request_timeout = request_timeout
        self._sleep = sleep
        self._monotonic = monotonic

    def _call(self, method, path, body=None, timeout=None):
        url = f"{BASE_URL}{path}"
        timeout = self._request_timeout if timeout is None else timeout
        try:
            if method == "POST":
                resp = self._session.post(url, json=body, headers=self._headers, timeout=timeout)
            else:
                resp = self._session.get(url, headers=self._headers, timeout=timeout)
        except requests.Timeout:
            raise MonidTimeout(f"{method} {path} timed out") from None
        except requests.RequestException as exc:
            raise MonidError(f"{method} {path} failed: {type(exc).__name__}") from None
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        return resp.status_code, payload

    @staticmethod
    def _cost(run):
        cost = run.get("cost")
        if isinstance(cost, dict) and isinstance(cost.get("value"), (int, float)):
            return float(cost["value"])
        billing = run.get("billing")
        reported = billing.get("reportedCost") if isinstance(billing, dict) else None
        if (
            isinstance(reported, dict)
            and reported.get("unit") in MICRO
            and isinstance(reported.get("value"), (int, float))
        ):
            return float(reported["value"]) * MICRO[reported["unit"]]
        return None

    def _charge(self, run, max_cost_usd):
        cost = self._cost(run)
        self.spent_usd += cost if cost is not None else max_cost_usd

    @staticmethod
    def _provider_response(run):
        response = run.get("providerResponse")
        return response if isinstance(response, dict) else {}

    @classmethod
    def _error_text(cls, run):
        if not isinstance(run, dict):
            return None
        parts = (run.get("message"), cls._provider_response(run).get("error"))
        return " ".join(str(part)[:ERROR_CHARS] for part in parts if part) or None

    def run(self, provider, endpoint, body, max_cost_usd, path=()):
        if self.spent_usd + max_cost_usd > self.cap_usd:
            raise MonidCapError(
                f"spend cap ${self.cap_usd:.4f} would be passed "
                f"(spent ${self.spent_usd:.4f}, run max ${max_cost_usd:.4f})"
            )
        try:
            status, run = self._call(
                "POST",
                "/run",
                {
                    "provider": provider,
                    "endpoint": endpoint,
                    "input": {"body": body},
                    "maxCost": max_cost_usd,
                },
            )
        except MonidError:
            self.spent_usd += max_cost_usd
            raise
        if status == 202:
            # An accepted run may be billed even if polling never sees it end, or its body cannot be
            # read, so its max cost stays counted until the run's own result replaces it.
            reserved_from = self.spent_usd
            self.spent_usd += max_cost_usd
            if not isinstance(run, dict):
                raise MonidError(f"{provider}{endpoint} HTTP {status}: {self._error_text(run)}")
            run = self._poll(run.get("runId"))
            self.spent_usd = reserved_from
        elif not 200 <= status < 300 or not isinstance(run, dict):
            if isinstance(run, dict) and RUN_KEYS & run.keys() and run.get("status") != "BLOCKED":
                self._charge(run, max_cost_usd)
            raise MonidError(f"{provider}{endpoint} HTTP {status}: {self._error_text(run)}")
        return self._result(provider, endpoint, run, max_cost_usd, path)

    def _poll(self, run_id):
        if not run_id:
            raise MonidError("async run had no runId")
        deadline = self._monotonic() + self._poll_timeout
        while True:
            self._sleep(max(min(self._poll_interval, deadline - self._monotonic()), 0))
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise MonidError(f"run did not finish within {self._poll_timeout:.0f}s")
            status, run = self._call("GET", f"/runs/{run_id}", timeout=min(self._request_timeout, remaining))
            if not 200 <= status < 300 or not isinstance(run, dict):
                raise MonidError(f"poll HTTP {status}")
            if run.get("status") in FINAL_STATUSES:
                return run

    def _result(self, provider, endpoint, run, max_cost_usd, path):
        if run.get("status") in FINAL_STATUSES - {"BLOCKED"}:
            self._charge(run, max_cost_usd)
        if run.get("status") != "COMPLETED":
            raise MonidError(f"{provider}{endpoint} ended {run.get('status')}")
        provider_status = self._provider_response(run).get("httpStatus", 200)
        if isinstance(provider_status, bool) or not isinstance(provider_status, int) or provider_status >= 400:
            raise MonidError(f"{provider}{endpoint} provider HTTP {provider_status}: {self._error_text(run)}")
        result = run.get("output")
        for key in path:
            result = result.get(key) if isinstance(result, dict) else None
        if not isinstance(result, list):
            raise MonidError(f"{provider}{endpoint} returned no result list")
        return result

    def balance_usd(self):
        status, payload = self._call("GET", "/wallet/balance")
        try:
            return float(payload["balance"]["value"])
        except (KeyError, TypeError, ValueError):
            raise MonidError(f"balance HTTP {status} unreadable") from None
