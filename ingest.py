"""Main pipeline: fetch signals, extract with an LLM, save, score, report.

Examples:
  python ingest.py --dry-run --limit 3 --max-extract 6     (no database writes, tiny cost)
  python ingest.py                                          (full run)
"""
import argparse
import json
import logging
import sys
import uuid
from datetime import datetime, timedelta, timezone

import config
from alerting import send_alert
from db import Warehouse
from extract import call_llm, clean_domain, domain_resolves, validate
from runlog import StageRun
from scoring import score_company
from sources import SIGNAL_QUERIES, exa_search

log = logging.getLogger("sps")
MAX_ATTEMPTS = 3


def parse_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def start_date_for(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def dead_letter(wh, run_id, stage, payload, error):
    wh.execute(
        "insert into sps.dead_letter (run_id, stage, payload, error) values (%s, %s, %s, %s)",
        (str(run_id), stage, json.dumps(payload), str(error)[:1000]),
    )


def fetch_stage(wh, run_id, days, limit):
    start = start_date_for(days)
    with StageRun(wh, run_id, "fetch") as st:
        for q in SIGNAL_QUERIES:
            try:
                results = exa_search(q["query"], limit, start, q.get("category"))
            except Exception as exc:
                st.add("queries_failed")
                st.mark_partial()
                dead_letter(wh, run_id, "fetch", {"query": q["name"]}, exc)
                continue
            st.add("queries_ok")
            for r in results:
                url = r.get("url")
                if not url:
                    continue
                rows = wh.query(
                    "insert into sps.raw_signals (run_id, source_query, url, title, published_at, content_excerpt) "
                    "values (%s, %s, %s, %s, %s, %s) on conflict (url) do nothing returning id",
                    (str(run_id), q["name"], url, r.get("title"), parse_date(r.get("publishedDate")), (r.get("text") or "")[:3000]),
                )
                st.add("new_raw" if rows else "already_seen")


def extract_stage(wh, run_id, max_extract):
    touched = set()
    with StageRun(wh, run_id, "extract") as st:
        pending = wh.query(
            "select id, title, url, published_at, content_excerpt from sps.raw_signals "
            "where processed = false and attempts < %s order by id desc limit %s",
            (MAX_ATTEMPTS, max_extract),
        )
        st.add("pending", len(pending))
        for row in pending:
            try:
                parsed = call_llm(row["title"], row["url"], row["content_excerpt"])
            except Exception as exc:
                wh.execute("update sps.raw_signals set attempts = attempts + 1 where id = %s", (row["id"],))
                dead_letter(wh, run_id, "extract", {"raw_signal_id": row["id"], "url": row["url"]}, exc)
                st.add("llm_failed")
                st.mark_partial()
                continue

            result = validate(parsed)
            if result is None:
                wh.execute("update sps.raw_signals set processed = true where id = %s", (row["id"],))
                st.add("no_signal")
                continue

            try:
                domain = clean_domain(result["company_domain"])
                valid = domain_resolves(domain) if domain else None
                company = wh.query(
                    "insert into sps.companies (name, name_key, domain, domain_valid) values (%s, %s, %s, %s) "
                    "on conflict (name_key) do update set "
                    "domain = coalesce(sps.companies.domain, excluded.domain), "
                    "domain_valid = coalesce(sps.companies.domain_valid, excluded.domain_valid), "
                    "updated_at = now() returning id",
                    (result["company_name"], result["name_key"], domain, valid),
                )[0]["id"]
                wh.execute(
                    "insert into sps.signals (company_id, raw_signal_id, signal_type, retailer, evidence, confidence, signal_date, source_url) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (company_id, signal_type, source_url) do nothing",
                    (company, row["id"], result["signal_type"], result["retailer"], result["evidence"],
                     result["confidence"], row["published_at"], row["url"]),
                )
                wh.execute("update sps.raw_signals set processed = true where id = %s", (row["id"],))
                touched.add(company)
                st.add("signals_saved")
            except Exception as exc:
                wh.execute("update sps.raw_signals set attempts = attempts + 1 where id = %s", (row["id"],))
                dead_letter(wh, run_id, "extract_save", {"raw_signal_id": row["id"], "result": result}, exc)
                st.add("save_failed")
                st.mark_partial()
    return touched


def score_stage(wh, run_id, company_ids):
    with StageRun(wh, run_id, "score") as st:
        for cid in company_ids:
            signals = wh.query(
                "select signal_type, confidence, signal_date from sps.signals where company_id = %s", (cid,)
            )
            score, tier = score_company(signals)
            wh.execute(
                "update sps.companies set score = %s, tier = %s, updated_at = now() where id = %s", (score, tier, cid)
            )
            st.add(f"tier_{tier}")
        st.add("companies_scored", len(company_ids))


def summary(wh, run_id):
    rows = wh.query("select tier, count(*) as n from sps.companies group by tier order by tier")
    tiers = {f"tier {r['tier']}": r["n"] for r in rows}
    failures = wh.query(
        "select count(*) as n from sps.dead_letter where run_id = %s", (str(run_id),)
    )[0]["n"]
    send_alert(f"run {str(run_id)[:8]} finished. Companies by tier: {tiers}. Failures this run: {failures}.", level="info")


def run_full(args):
    wh = Warehouse(config.database_url())
    run_id = uuid.uuid4()
    try:
        fetch_stage(wh, run_id, args.days, args.limit)
        touched = extract_stage(wh, run_id, args.max_extract)
        score_stage(wh, run_id, touched)
        summary(wh, run_id)
        return 0
    finally:
        wh.close()


def run_dry(args):
    """Fetches and extracts but writes nothing. Costs a few search and model calls."""
    start = start_date_for(args.days)
    grouped = {}
    calls = 0
    for q in SIGNAL_QUERIES:
        for r in exa_search(q["query"], args.limit, start, q.get("category")):
            if calls >= args.max_extract:
                break
            calls += 1
            try:
                result = validate(call_llm(r.get("title"), r.get("url"), r.get("text")))
            except Exception as exc:
                print(f"EXTRACT FAILED {r.get('url')}: {exc}")
                continue
            if result is None:
                print(f"no signal: {r.get('title')}")
                continue
            entry = grouped.setdefault(result["name_key"], {"name": result["company_name"], "signals": []})
            entry["signals"].append(
                {"signal_type": result["signal_type"], "confidence": result["confidence"],
                 "signal_date": parse_date(r.get("publishedDate"))}
            )
            print(f"SIGNAL {result['company_name']} | {result['signal_type']} | {result['retailer']} | {result['evidence']}")
    print("\nScores:")
    for entry in grouped.values():
        score, tier = score_company(entry["signals"])
        print(f"  {entry['name']}: score {score}, tier {tier}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="SPS signal pipeline")
    parser.add_argument("--dry-run", action="store_true", help="No database writes")
    parser.add_argument("--days", type=int, default=60, help="Lookback window in days")
    parser.add_argument("--limit", type=int, default=10, help="Search results per query")
    parser.add_argument("--max-extract", type=int, default=40, help="Cap on model calls per run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    try:
        return run_dry(args) if args.dry_run else run_full(args)
    except Exception as exc:
        log.exception("Run aborted")
        send_alert(f"run aborted: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
