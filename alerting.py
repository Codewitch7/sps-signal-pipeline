"""Alerts. Sends each alert to the n8n webhook (which posts to Slack) and, if set, straight to a
Slack webhook too. This module never raises, so an alert problem can never crash the pipeline."""
import logging

import requests

import config

log = logging.getLogger("sps")
ICONS = {"error": ":rotating_light:", "warn": ":warning:", "info": ":white_check_mark:"}


def _post(url, payload):
    try:
        resp = requests.post(url, json=payload, timeout=10)
        return 200 <= resp.status_code < 300
    except requests.RequestException as exc:
        log.warning("Alert delivery failed: %s", exc)
        return False


def send_alert(message, level="error"):
    text = f"{ICONS.get(level, '')} SPS signal pipeline: {message}"
    log.log(logging.ERROR if level == "error" else logging.INFO, text)
    delivered = False
    n8n_url = config.get("N8N_ALERT_URL")
    if n8n_url:
        delivered = _post(n8n_url, {"text": text, "level": level}) or delivered
    slack_url = config.slack_webhook()
    if slack_url:
        delivered = _post(slack_url, {"text": text}) or delivered
    return delivered