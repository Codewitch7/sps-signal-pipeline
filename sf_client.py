"""Salesforce connection. Borrows a fresh login token from the Salesforce CLI on every run,
so there is no connected app to set up and no password stored in this project.

Note: since May 2026 the CLI hides the token in 'sf org display'. The token now comes from
'sf org auth show-access-token'. It is held in memory only and is never printed or logged."""
import json
import shutil
import subprocess

import config
from http_utils import request_with_retry

BATCH_SIZE = 200  # Salesforce allows up to 200 records per upsert call


def _run_cli(args, what):
    sf = shutil.which("sf")
    if not sf:
        raise RuntimeError("Salesforce CLI (sf) was not found. Open a new terminal and try again.")
    proc = subprocess.run(
        [sf] + args + ["--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"Could not read Salesforce CLI output for '{what}'. {proc.stderr[:300]}")
    if proc.returncode != 0 or data.get("status") != 0:
        raise RuntimeError(f"Salesforce CLI could not run '{what}'. {str(data.get('message', ''))[:300]}")
    return data["result"]


def cli_session(alias):
    info = _run_cli(["org", "display", "--target-org", alias], "sf org display")
    secret = _run_cli(["org", "auth", "show-access-token", "--target-org", alias], "sf org auth show-access-token")
    token = secret.get("accessToken")
    if not token or "REDACTED" in str(token):
        raise RuntimeError(
            f"The Salesforce CLI did not return a usable token for '{alias}'. "
            f"Run: sf org login web --alias {alias}  and try again."
        )
    return {
        "token": token,
        "instance": info["instanceUrl"].rstrip("/"),
        "version": str(info.get("apiVersion") or "62.0"),
    }


class SalesforceClient:
    def __init__(self, alias=None):
        self.alias = alias or config.get("SF_ORG_ALIAS", "sps-dev")
        self._login()

    def _login(self):
        session = cli_session(self.alias)
        self.token = session["token"]
        self.instance = session["instance"]
        self.version = session["version"]

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def _base(self):
        return f"{self.instance}/services/data/v{self.version}"

    def upsert_accounts(self, records):
        """Upserts up to 200 Accounts on the SPS_Key__c external ID. Returns one result per record.
        A failure on one record does not stop the others (allOrNone is false)."""
        url = f"{self._base()}/composite/sobjects/Account/SPS_Key__c"
        body = {
            "allOrNone": False,
            "records": [{"attributes": {"type": "Account"}, **rec} for rec in records],
        }
        resp = None
        for attempt in (1, 2):
            resp = request_with_retry("PATCH", url, headers=self._headers(), json=body)
            if resp.status_code == 401 and attempt == 1:
                self._login()  # token expired, ask the CLI for a fresh one and try once more
                continue
            break
        if resp.status_code != 200:
            raise RuntimeError(f"Salesforce upsert failed: HTTP {resp.status_code} {resp.text[:500]}")
        return resp.json()

    def api_remaining(self):
        """Daily API calls left in this org. Logged on every run as a monitoring signal."""
        try:
            resp = request_with_retry("GET", f"{self._base()}/limits", headers=self._headers(), max_attempts=2)
            if resp.status_code == 200:
                return resp.json().get("DailyApiRequests", {}).get("Remaining")
        except Exception:
            pass
        return None