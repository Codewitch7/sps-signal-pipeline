"""LLM extraction plus the local filters that clean its output.

The model reads one article or job post and returns strict JSON. Local rules then reject
anything that is not a real supplier: retailers themselves, vague names, low confidence.
"""
import json
import re
import socket

import config
from http_utils import request_with_retry

ALLOWED_TYPES = {"retail_partnership", "retail_expansion", "edi_hiring"}
MIN_CONFIDENCE = 0.5

RETAILERS = [
    "walmart", "target", "costco", "kroger", "home depot", "lowes", "amazon", "best buy",
    "walgreens", "cvs", "albertsons", "whole foods", "sams club", "ulta beauty", "sephora",
    "macys", "nordstrom", "dollar general", "dollar tree", "publix", "aldi", "trader joes",
    "tj maxx", "kohls", "wayfair", "petco", "petsmart",
]
CORPORATE_SUFFIXES = {"inc", "llc", "ltd", "co", "corp", "corporation", "company", "limited", "plc", "gmbh"}

SYSTEM_PROMPT = """You read one news article or job post and extract a buying signal for a retail
EDI and supply chain data provider. Reply with JSON only, using exactly these keys:

{
  "company_name": the supplier or brand that is selling products or hiring, or null,
  "company_domain": the company website domain only if it appears in the text, or null,
  "signal_type": "retail_partnership" or "retail_expansion" or "edi_hiring" or "none",
  "retailer": the retailer named in the text, or null,
  "evidence": one sentence of under 30 words in your own words describing the signal,
  "confidence": a number from 0 to 1
}

Rules:
- company_name must be the supplier or brand, never the retailer and never a news outlet.
- retail_partnership means the brand just landed or announced a deal with a named retailer.
- retail_expansion means the brand is growing into more stores or national retail.
- edi_hiring means the company is hiring for EDI, retail compliance or supply chain data roles.
- If the text is about a retailer itself, a generic trend, or no clear company, use signal_type "none".
- Be conservative. Lower the confidence when details are vague."""


def normalize_name(name):
    text = re.sub(r"['\u2019]", "", (name or "").lower())
    text = text.replace("&", " and ")
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    while tokens and tokens[-1] in CORPORATE_SUFFIXES:
        tokens.pop()
    if tokens and tokens[0] == "the":
        tokens.pop(0)
    return " ".join(tokens)


RETAILER_KEYS = {normalize_name(r) for r in RETAILERS}


def clean_domain(value):
    if not value:
        return None
    host = re.sub(r"^https?://", "", str(value).strip().lower())
    host = host.split("/")[0].split("?")[0]
    host = re.sub(r"^www\.", "", host)
    return host if "." in host and " " not in host else None


def domain_resolves(domain):
    try:
        socket.getaddrinfo(domain, 80)
        return True
    except OSError:
        return False


def parse_json(raw):
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"No JSON object found in model output: {text[:120]}")
    return json.loads(text[start : end + 1])


def call_llm(title, url, text):
    llm = config.llm_settings()
    user_content = f"Title: {title or ''}\nURL: {url}\n\nText:\n{(text or '')[:3000]}"
    resp = request_with_retry(
        "POST",
        f"{llm['base_url']}/chat/completions",
        headers={"Authorization": f"Bearer {llm['api_key']}", "Content-Type": "application/json"},
        json={
            "model": llm["model"],
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        },
    )
    resp.raise_for_status()
    raw = resp.json()["choices"][0]["message"]["content"]
    return parse_json(raw)


def validate(parsed):
    """Returns a clean dict, or None when this is not a usable signal."""
    signal_type = str(parsed.get("signal_type", "")).strip().lower()
    if signal_type not in ALLOWED_TYPES:
        return None
    name = (parsed.get("company_name") or "").strip()
    if len(name) < 2 or len(name) > 80:
        return None
    key = normalize_name(name)
    if not key or key in RETAILER_KEYS:
        return None
    try:
        confidence = float(parsed.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))
    if confidence < MIN_CONFIDENCE:
        return None
    return {
        "company_name": name,
        "name_key": key,
        "company_domain": parsed.get("company_domain"),
        "signal_type": signal_type,
        "retailer": (parsed.get("retailer") or None),
        "evidence": (parsed.get("evidence") or "")[:400],
        "confidence": confidence,
    }
