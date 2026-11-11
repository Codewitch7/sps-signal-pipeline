"""Signal sources. Each query targets one kind of buying signal for an EDI and retail data provider.

Hypothesis behind the motion: a brand that just landed a big retailer, or is hiring EDI and
compliance staff, is about to need retail connectivity. Those are the moments to reach out.
"""
import config
from http_utils import request_with_retry

SIGNAL_QUERIES = [
    {
        "name": "retail_partnership",
        "query": "Consumer brand announces new retail partnership, products now available in Walmart, Target, Costco or Kroger stores",
        "category": "news",
    },
    {
        "name": "retail_expansion",
        "query": "Growing food, beauty or consumer goods brand expands into national retail chains and big box stores",
        "category": "news",
    },
    {
        "name": "edi_hiring",
        "query": "Job posting for EDI coordinator, EDI analyst or retail compliance specialist at a consumer products or supplier company",
        "category": None,
    },
]


def exa_search(query, num_results, start_date, category=None):
    payload = {
        "query": query,
        "numResults": num_results,
        "type": "auto",
        "startPublishedDate": start_date,
        "contents": {"text": {"maxCharacters": 2500}},
    }
    if category:
        payload["category"] = category
    resp = request_with_retry(
        "POST",
        "https://api.exa.ai/search",
        headers={"x-api-key": config.exa_api_key(), "Content-Type": "application/json"},
        json=payload,
    )
    resp.raise_for_status()
    return resp.json().get("results", [])
