"""
Live Microservice Context Service.
Fetches real-time active policies, user subscriptions, and claims from the Spring Boot
microservices so the chatbot answers dynamically using live account and catalog state.
"""

from concurrent.futures import ThreadPoolExecutor
import logging
import httpx

from app.config import settings

logger = logging.getLogger(__name__)


def _safe_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 1.2):
    """Performs a fast non-blocking GET request, returning parsed JSON or None on failure."""
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers=headers or {})
        if resp.status_code == 200:
            return resp.json()
    except Exception as exc:
        logger.debug("Live microservice lookup skipped (%s): %s", url, exc)
    return None


def _unwrap_data(payload):
    """Extracts Spring Boot ApiResponse.data list/dict if wrapped."""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _format_policies_catalog(raw) -> str | None:
    items = _unwrap_data(raw)
    if not isinstance(items, list) or not items:
        return None
    lines = ["Live Active Insurance Plans (from user-policy-service):"]
    for p in items[:10]:
        if not isinstance(p, dict):
            continue
        name = p.get("policyName") or p.get("name") or f"Policy #{p.get('id')}"
        premium = p.get("monthlyPremium")
        benefit = p.get("monthlyBenefit") or p.get("coverageAmount")
        months = p.get("coverageMonths") or p.get("durationMonths")
        waiting = p.get("waitingPeriodDays")
        desc = p.get("description") or ""
        parts = [f"- {name}"]
        if premium is not None:
            parts.append(f"Premium: INR {premium}/month")
        if benefit is not None:
            parts.append(f"Benefit: INR {benefit}/month")
        if months is not None:
            parts.append(f"Duration: {months} months")
        if waiting is not None:
            parts.append(f"Waiting Period: {waiting} days")
        if desc:
            parts.append(f"Details: {str(desc)[:140]}")
        lines.append(" | ".join(parts))
    return "\n".join(lines) if len(lines) > 1 else None


def _format_my_policies(raw) -> str | None:
    items = _unwrap_data(raw)
    if isinstance(items, dict) and "content" in items:
        items = items["content"]
    if not isinstance(items, list) or not items:
        return None
    lines = ["Customer's Active / Subscribed Policies:"]
    for up in items[:8]:
        if not isinstance(up, dict):
            continue
        name = up.get("policyName") or (up.get("policy") or {}).get("policyName") or f"Subscription #{up.get('id')}"
        status = up.get("status", "UNKNOWN")
        waiting_end = up.get("waitingPeriodEndDate") or up.get("waitingEndDate")
        premium = up.get("monthlyPremium")
        benefit = up.get("monthlyBenefit")
        parts = [f"- {name} (Status: {status})"]
        if premium is not None:
            parts.append(f"Monthly Premium: INR {premium}")
        if benefit is not None:
            parts.append(f"Monthly Benefit: INR {benefit}")
        if waiting_end:
            parts.append(f"Waiting Period Ends: {waiting_end}")
        lines.append(" | ".join(parts))
    return "\n".join(lines) if len(lines) > 1 else None


def _format_my_claims(raw) -> str | None:
    items = _unwrap_data(raw)
    if isinstance(items, dict) and "content" in items:
        items = items["content"]
    if not isinstance(items, list) or not items:
        return None
    lines = ["Customer's Submitted Claims:"]
    for c in items[:8]:
        if not isinstance(c, dict):
            continue
        claim_num = c.get("claimNumber") or c.get("id")
        status = c.get("status") or c.get("claimStatus") or "UNKNOWN"
        amount = c.get("claimAmount") or c.get("requestedAmount")
        reason = c.get("separationReason") or c.get("reason")
        parts = [f"- Claim {claim_num} (Status: {status})"]
        if amount is not None:
            parts.append(f"Amount: INR {amount}")
        if reason:
            parts.append(f"Reason: {reason}")
        lines.append(" | ".join(parts))
    return "\n".join(lines) if len(lines) > 1 else None


def fetch_live_platform_context(bearer_token: str | None = None) -> str | None:
    """
    Fetches live catalog & user-specific policy/claim data in parallel from Spring Boot services.
    Returns formatted context string or None if services are unavailable.
    """
    headers = {"Accept": "application/json"}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    tasks: list[tuple[str, str]] = [
        ("catalog", f"{settings.USER_SERVICE_URL}/api/v1/policies"),
    ]
    if bearer_token:
        tasks.append(("my_policies", f"{settings.USER_SERVICE_URL}/api/v1/user-policies/my-policies"))
        tasks.append(("my_claims", f"{settings.CLAIMS_SERVICE_URL}/api/v1/claims/my-claims"))

    results: dict[str, object] = {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        future_map = {
            key: pool.submit(_safe_get_json, url, headers)
            for key, url in tasks
        }
        for key, fut in future_map.items():
            results[key] = fut.result()

    sections: list[str] = []
    if results.get("catalog"):
        formatted = _format_policies_catalog(results["catalog"])
        if formatted:
            sections.append(formatted)
    if results.get("my_policies"):
        formatted = _format_my_policies(results["my_policies"])
        if formatted:
            sections.append(formatted)
    if results.get("my_claims"):
        formatted = _format_my_claims(results["my_claims"])
        if formatted:
            sections.append(formatted)

    return "\n\n".join(sections) if sections else None
