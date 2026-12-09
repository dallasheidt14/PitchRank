import time

import requests

BASE_URL = "https://api.monid.ai/v1"
FINAL_STATUSES = {"COMPLETED", "FAILED", "BLOCKED", "STOPPED", "TIMED_OUT"}
MICRO = {"MICRO_DOLLAR": 1e-6, "CENT": 0.01, "DOLLAR": 1.0}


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
        cap_usd=0.25,
        session=None,
        poll_interval=5.0,
        poll_timeout=120.0,
        request_timeout=150,
        sleep=time.sleep,
    ):
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        self._session = session or requests.Session()
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
        self._request_timeout = request_timeout
        self._sleep = sleep

    def _call(self, method, path, body=None):
        url = f"{BASE_URL}{path}"
        try:
            if method == "POST":
                resp = self._session.post(
                    url, json=body, headers=self._headers, timeout=self._request_timeout
                )
            else:
                resp = self._session.get(url, headers=self._headers, timeout=self._request_timeout)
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
        reported = (run.get("billing") or {}).get("reportedCost")
        if isinstance(reported, dict) and reported.get("unit") in MICRO:
            return float(reported["value"]) * MICRO[reported["unit"]]
        return None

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
        except MonidTimeout:
            self.spent_usd += max_cost_usd
            raise
        if not 200 <= status < 300 or not isinstance(run, dict):
            message = run.get("message") if isinstance(run, dict) else None
            raise MonidError(f"{provider}{endpoint} HTTP {status}: {message}")
        if status == 202:
            run = self._poll(run.get("runId"))
        return self._result(provider, endpoint, run, max_cost_usd, path)

    def _poll(self, run_id):
        if not run_id:
            raise MonidError("async run had no runId")
        deadline = int(self._poll_timeout / self._poll_interval)
        for _ in range(deadline):
            self._sleep(self._poll_interval)
            status, run = self._call("GET", f"/runs/{run_id}")
            if not 200 <= status < 300 or not isinstance(run, dict):
                raise MonidError(f"poll HTTP {status}")
            if run.get("status") in FINAL_STATUSES:
                return run
        raise MonidError(f"run did not finish within {self._poll_timeout:.0f}s")

    def _result(self, provider, endpoint, run, max_cost_usd, path):
        cost = self._cost(run)
        if run.get("status") in FINAL_STATUSES - {"BLOCKED"}:
            self.spent_usd += cost if cost is not None else max_cost_usd
        if run.get("status") != "COMPLETED":
            raise MonidError(f"{provider}{endpoint} ended {run.get('status')}")
        provider_status = (run.get("providerResponse") or {}).get("httpStatus", 200)
        if provider_status >= 400:
            raise MonidError(f"{provider}{endpoint} provider HTTP {provider_status}")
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
