"""Finds official websites for scored companies that do not have one yet, using Exa search.

Only tier 1 and 2 companies are looked up, to keep it cheap. The match rules are deliberately
strict: a wrong website is worse than a blank one, so unsure cases are left empty.

Examples:
  python enrich_domains.py --dry-run     (shows matches, writes nothing)
  python enrich_domains.py               (saves websites to Supabase)
"""
import argparse
import logging
import sys
import uuid

import config
from alerting import send_alert
from db import Warehouse
from extract import clean_domain, domain_resolves
from http_utils import request_with_retry
from ingest import dead_letter
from runlog import StageRun

log = logging.getLogger("sps")

# Sites that describe companies but are not the company's own website.
BLOCKED = {
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "tiktok.com",
    "wikipedia.org", "crunchbase.com", "bloomberg.com", "zoominfo.com", "dnb.com", "indeed.com",
    "glassdoor.com", "ziprecruiter.com", "pitchbook.com", "apollo.io", "rocketreach.co", "cbinsights.com",
    "prnewswire.com", "businesswire.com", "globenewswire.com", "yahoo.com", "reuters.com", "amazon.com",
    "walmart.com", "target.com", "reddit.com", "medium.com", "bizjournals.com", "owler.com",
}
MULTI_PART_TLDS = {"co.uk", "com.au", "co.jp", "co.nz", "com.br", "co.in", "com.mx", "co.za", "com.sg", "com.cn"}
GENERIC = {"the", "and", "inc", "llc", "ltd", "co", "corp", "company", "group", "holdings",
           "international", "usa", "america", "global"}


def squash(text):
    """Lowercase letters and digits only, single spaces. Used to compare names and page text."""
    out = []
    for ch in (text or "").lower():
        out.append(ch if ch.isalnum() else " ")
    return " ".join("".join(out).split())


def registrable(host):
    labels = host.lower().split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in MULTI_PART_TLDS:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host.lower()


def pick_domain(name_key, results):
    """Returns the company's own domain from search results, or None when not confident.

    A site is accepted only when its name part is the company name written without spaces
    (optionally with a leading 'the'), or, for multi word names, the first word alone while the
    page title or text contains the full company name. A short name inside a longer unrelated
    domain, such as orca inside orcabay, is never accepted."""
    tokens = [t for t in name_key.split() if len(t) >= 3 and t not in GENERIC]
    if not tokens:
        return None
    joined = "".join(tokens)
    full = name_key.replace(" ", "")
    exact_labels = {joined, "the" + joined, full, "the" + full}
    brand_label = tokens[0] if len(tokens) > 1 else None
    for res in results:
        host = clean_domain(res.get("url"))
        if not host:
            continue
        domain = registrable(host)
        if domain in BLOCKED:
            continue
        label = domain.split(".")[0].replace("-", "")
        if label in exact_labels:
            return domain
        if brand_label and label == brand_label:
            text = squash((res.get("title") or "") + " " + (res.get("text") or "")[:400])
            if name_key in text:
                return domain
    return None


def search_site(company_name):
    resp = request_with_retry(
        "POST",
        "https://api.exa.ai/search",
        headers={"x-api-key": config.exa_api_key(), "Content-Type": "application/json"},
        json={
            "query": f"{company_name} official website",
            "numResults": 6,
            "type": "auto",
            "contents": {"text": {"maxCharacters": 400}},
        },
    )
    resp.raise_for_status()
    return resp.json().get("results", [])


def run_enrich(args):
    wh = Warehouse(config.database_url())
    run_id = uuid.uuid4()
    try:
        where = "tier in (1, 2) and domain is null"
        if not args.retry_missing:
            where += " and domain_valid is null"
        rows = wh.query(
            f"select id, name, name_key from sps.companies where {where} order by score desc limit %s",
            (args.max,),
        )
        if args.dry_run:
            print(f"{len(rows)} companies need a website. Nothing is saved in a dry run.\n")
            for row in rows:
                domain = pick_domain(row["name_key"], search_site(row["name"]))
                print(f"{row['name']}: {domain or 'no confident match'}")
            return 0

        with StageRun(wh, run_id, "enrich") as st:
            st.add("candidates", len(rows))
            for row in rows:
                try:
                    domain = pick_domain(row["name_key"], search_site(row["name"]))
                except Exception as exc:
                    dead_letter(wh, run_id, "enrich", {"company_id": row["id"], "name": row["name"]}, exc)
                    st.add("failed")
                    st.mark_partial()
                    continue
                if domain:
                    wh.execute(
                        "update sps.companies set domain = %s, domain_valid = %s, updated_at = now() where id = %s",
                        (domain, domain_resolves(domain), row["id"]),
                    )
                    st.add("found")
                else:
                    wh.execute("update sps.companies set domain_valid = false where id = %s", (row["id"],))
                    st.add("not_found")
        send_alert(f"website enrichment finished: {st.counts}", level="info")
        return 0
    finally:
        wh.close()


def main():
    parser = argparse.ArgumentParser(description="Find websites for scored companies")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max", type=int, default=25, help="Max companies to look up per run")
    parser.add_argument("--retry-missing", action="store_true", help="Also retry companies that failed before")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    try:
        return run_enrich(args)
    except Exception as exc:
        log.exception("Enrichment aborted")
        send_alert(f"enrichment aborted: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
