"""Salesforce connection.

Two ways to get a login token, chosen automatically:
  1. In the cloud (GitHub Actions): the SFDX_AUTH_URL secret holds a long lived login key. This file
     exchanges it for a short lived access token directly, with no Salesforce CLI needed.
  2. On your own computer: it borrows a fresh token from the Salesforce CLI session instead.

Tokens are held in memory only and are never printed or logged."""
import json
import shutil
import subprocess

import config
from http_utils import request_with_retry

BATCH_SIZE = 200  # Salesforce allows up to 200 records per upsert call


def parse_auth_url(auth_url):
    """Splits force://CLIENTID:SECRET:REFRESHTOKEN@HOST into its parts. Never echoes the values."""
    text = (auth_url or "").strip()
    if not text.startswith("force://") or "@" not in text:
        raise ValueError("SFDX_AUTH_URL is not in the expected format. It should start with force:// and contain an @ sign.")
    creds, host = text[len("force://"):].rsplit("@", 1)
    parts = creds.split(":", 2)
    if len(parts) != 3 or not parts[2]:
        raise ValueError("SFDX_AUTH_URL is missing its token section. Copy the whole line again.")
    client_id, client_secret, refresh_token = parts
    host = host.replace("https://", "").strip("/")
    if not host:
        raise ValueError("SFDX_AUTH_URL is missing the org address at the end.")
    return (client_id or "PlatformCLI"), client_secret, refresh_token, host


def session_from_auth_url(auth_url):
    client_id, client_secret, refresh_token, host = parse_auth_url(auth_url)
    form = {"grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh_token}
    if client_secret:
        form["client_secret"] = client_secret
    resp = request_with_retry("POST", f"https://{host}/services/oauth2/token", data=form)
    if resp.status_code != 200:
        try:
            err = resp.json()
            detail = f"{err.get('error')}: {err.get('error_description')}"
        except ValueError:
            detail = resp.text[:200]
        raise RuntimeError(f"Salesforce login failed (HTTP {resp.status_code}). {detail}")
    body = resp.json()
    return {
        "token": body["access_token"],
        "instance": body["instance_url"].rstrip("/"),
        "version": str(config.get("SF_API_VERSION", "62.0")),
    }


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
        auth_url = config.get("SFDX_AUTH_URL")
        session = session_from_auth_url(auth_url) if auth_url else cli_session(self.alias)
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
                self._login()  # token expired, get a fresh one and try once more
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
