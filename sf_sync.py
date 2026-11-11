"""Pushes tier 1 and 2 companies from Supabase into Salesforce Accounts.

Examples:
  python sf_sync.py --dry-run     (shows what would be sent, sends nothing)
  python sf_sync.py               (real sync)
"""
import argparse
import json
import logging
import sys
import uuid

import config
from alerting import send_alert
from db import Warehouse
from ingest import dead_letter
from runlog import StageRun
from sf_client import BATCH_SIZE, SalesforceClient

log = logging.getLogger("sps")

SYNC_SQL = """
select c.id, c.name, c.name_key, c.domain, c.domain_valid, c.score, c.tier,
       string_agg(distinct s.signal_type, ', ') as signal_types,
       string_agg(distinct s.retailer, ', ') filter (where s.retailer is not null) as retailers,
       string_agg(left(s.evidence, 250), ' | ') as evidence,
       max(s.signal_date)::date as last_signal_date
from sps.companies c
join sps.signals s on s.company_id = c.id
where c.tier in (1, 2)
  and (c.synced_at is null or c.updated_at > c.synced_at)
group by c.id
order by c.score desc
limit %s
"""


def build_record(row):
    record = {
        "Name": row["name"][:255],
        "SPS_Key__c": row["name_key"],
        "SPS_Score__c": float(row["score"]),
        "SPS_Tier__c": int(row["tier"]),
        "SPS_Signal_Types__c": (row["signal_types"] or "")[:255],
        "SPS_Retailers__c": (row["retailers"] or "")[:255],
        "SPS_Evidence__c": (row["evidence"] or "")[:2000],
        "SPS_Domain_Valid__c": bool(row["domain_valid"]),
    }
    if row["domain"]:
        record["Website"] = f"https://{row['domain']}"
    if row["last_signal_date"]:
        record["SPS_Last_Signal_Date__c"] = row["last_signal_date"].isoformat()
    return record


def chunk(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def split_results(rows, results):
    """Pairs each source row with its Salesforce result. Returns (succeeded, failed)."""
    succeeded, failed = [], []
    for row, res in zip(rows, results):
        if res.get("success"):
            succeeded.append((row, res.get("id"), bool(res.get("created"))))
        else:
            failed.append((row, res.get("errors") or []))
    return succeeded, failed


def run_sync(args):
    wh = Warehouse(config.database_url())
    run_id = uuid.uuid4()
    try:
        rows = wh.query(SYNC_SQL, (args.limit,))
        if args.dry_run:
            print(f"{len(rows)} companies ready to sync. Nothing is sent in a dry run.\n")
            for row in rows:
                print(json.dumps(build_record(row), indent=2, default=str))
            return 0

        client = SalesforceClient()
        with StageRun(wh, run_id, "sync") as st:
            st.add("ready", len(rows))
            st.counts["sf_api_remaining"] = client.api_remaining()
            for batch in chunk(rows, BATCH_SIZE):
                results = client.upsert_accounts([build_record(r) for r in batch])
                succeeded, failed = split_results(batch, results)
                for row, sf_id, created in succeeded:
                    wh.execute(
                        "update sps.companies set salesforce_id = %s, synced_at = now() where id = %s",
                        (sf_id, row["id"]),
                    )
                    st.add("created" if created else "updated")
                for row, errors in failed:
                    dead_letter(wh, run_id, "sync", {"company_id": row["id"], "name": row["name"]}, json.dumps(errors))
                    st.add("failed")
                    st.mark_partial()
        send_alert(f"sync finished: {st.counts}", level="info")
        return 0
    finally:
        wh.close()


def main():
    parser = argparse.ArgumentParser(description="Sync scored companies to Salesforce")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=200, help="Max companies per run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    try:
        return run_sync(args)
    except Exception as exc:
        log.exception("Sync aborted")
        send_alert(f"sync aborted: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
