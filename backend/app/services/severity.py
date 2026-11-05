"""Severity scoring engine for the SOC v2 ingestion pipeline.

Scoring rubric (documented, additive, clamped to [1, 10]; labels: <5 low,
>=5 medium, >=7 high, >=9 critical):

- base 3
- +2 single failed login: an authentication failure is a weak, noisy
  indicator on its own (credential typos, fat-fingered service accounts).
- +2 repeated failures (event reports attempts/count > 1): brute-force
  pattern evidence in the event itself.
- +1 / +1 / +1 / +2 for extracted ips / domains / urls / hashes: plain
  observable presence.
- +3 explicit IP threat-intelligence context: the event itself asserts the
  IP is malicious (payload fields ``threat_intel``, ``ip_reputation``,
  ``malicious_ips``, or ``ti_confidence`` with a truthy value). A bare IP,
  or a private/internal (RFC1918/loopback) IP, is NOT evidence of malice —
  private addresses appear in ordinary enterprise traffic and a failed
  login does not become malicious because an IP field exists.
- +2 suspicious keywords anywhere in the event (malware/exploit/ransomware/
  brute/unauthorized/attack/intrusion/credential/exfil/c2/...).
- +1 unknown source (not in KNOWN_SOURCES): unvetted telemetry origin.

A single failed login from a known source with an ordinary IP therefore
scores 6 (medium) — noise, not critical. Escalation to high/critical comes
from repetition, explicit threat-intelligence context, suspicious keywords,
or detection-rule matches (detections are escalated in
``app.services.v2_persist.persist_v2_pipeline_result``).
"""

from __future__ import annotations

import json
from typing import Any

from app.services.ioc_extractor import PRIVATE_IPV4_PREFIXES

KNOWN_SOURCES = frozenset(
    {
        "firewall",
        "ids",
        "ips",
        "edr",
        "siem",
        "crowdstrike",
        "sentinel",
        "defender",
        "webhook",
        "syslog",
        "waf",
        "proxy",
        "email_gateway",
    }
)

SUSPICIOUS_KEYWORDS = (
    "malware",
    "exploit",
    "ransomware",
    "brute",
    "unauthorized",
    "attack",
    "intrusion",
    "credential",
    "exfil",
    "c2",
    "command and control",
)

# Payload fields whose truthy value asserts verified IP malice (external
# threat-intelligence evidence shipped with the event).
IP_THREAT_CONTEXT_KEYS = ("threat_intel", "ip_reputation", "malicious_ips", "ti_confidence")

MIN_SEVERITY = 1
MAX_SEVERITY = 10
BASE_SEVERITY = 3

FAILED_LOGIN_SCORE = 2
REPEATED_FAILURE_SCORE = 2
IP_THREAT_CONTEXT_SCORE = 3
KEYWORD_SCORE = 2
UNKNOWN_SOURCE_SCORE = 1
HASH_SCORE = 2
IOC_SCORE = 1


def _is_failed_login(normalized_event: dict[str, Any]) -> bool:
    event_type = str(normalized_event.get("event_type", "")).lower()
    payload = normalized_event.get("payload") or {}
    status = str(payload.get("status", "")).lower()
    action = str(payload.get("action", "")).lower()
    result = str(payload.get("result", "")).lower()

    if "login" not in event_type and "auth" not in event_type:
        return False

    failure_tokens = {"failed", "failure", "denied", "reject", "blocked"}
    return (
        status in failure_tokens
        or action in failure_tokens
        or result in failure_tokens
        or payload.get("success") is False
    )


def _is_repeated_failure(normalized_event: dict[str, Any]) -> bool:
    payload = normalized_event.get("payload") or {}
    for key in ("attempts", "count", "failure_count", "failed_attempts"):
        value = payload.get(key)
        if isinstance(value, int) and value > 1:
            return True
        if isinstance(value, str) and value.isdigit() and int(value) > 1:
            return True
    return False


def _has_suspicious_keywords(normalized_event: dict[str, Any]) -> bool:
    blob = json.dumps(normalized_event, default=str).lower()
    return any(keyword in blob for keyword in SUSPICIOUS_KEYWORDS)


def _has_ip_threat_context(normalized_event: dict[str, Any]) -> bool:
    """True only when the event itself carries explicit evidence that an
    extracted IP is malicious (threat-intelligence verdict). Presence of an
    IP, or of a private/internal IP, is not malice evidence."""
    payload = normalized_event.get("payload") or {}
    for key in IP_THREAT_CONTEXT_KEYS:
        value = payload.get(key)
        if value:
            return True
    return False


def calculate_severity_explained(
    normalized_event: dict[str, Any], iocs: dict[str, list[str]]
) -> tuple[int, list[str]]:
    """Score the event and return (score, reasons) for explainability."""
    reasons: list[str] = []
    score = BASE_SEVERITY

    if _is_failed_login(normalized_event):
        score += FAILED_LOGIN_SCORE
        reasons.append(f"failed_login:+{FAILED_LOGIN_SCORE}")

    if _is_repeated_failure(normalized_event):
        score += REPEATED_FAILURE_SCORE
        reasons.append(f"repeated_failure:+{REPEATED_FAILURE_SCORE}")

    if iocs.get("ips"):
        score += IOC_SCORE
        reasons.append(f"ioc_ip:+{IOC_SCORE}")
    if iocs.get("domains"):
        score += IOC_SCORE
        reasons.append(f"ioc_domain:+{IOC_SCORE}")
    if iocs.get("urls"):
        score += IOC_SCORE
        reasons.append(f"ioc_url:+{IOC_SCORE}")
    if iocs.get("hashes"):
        score += HASH_SCORE
        reasons.append(f"ioc_hash:+{HASH_SCORE}")

    if _has_ip_threat_context(normalized_event):
        score += IP_THREAT_CONTEXT_SCORE
        reasons.append(f"ip_threat_context:+{IP_THREAT_CONTEXT_SCORE}")

    if _has_suspicious_keywords(normalized_event):
        score += KEYWORD_SCORE
        reasons.append(f"suspicious_keywords:+{KEYWORD_SCORE}")

    source = str(normalized_event.get("source", "")).lower()
    if source not in KNOWN_SOURCES:
        score += UNKNOWN_SOURCE_SCORE
        reasons.append(f"unknown_source:+{UNKNOWN_SOURCE_SCORE}")

    return max(MIN_SEVERITY, min(MAX_SEVERITY, score)), reasons


def calculate_severity(normalized_event: dict[str, Any], iocs: dict[str, list[str]]) -> int:
    """Rule engine scoring. Start at 3, apply additive rules, clamp to
    [1, 10]. See the module docstring for the documented rubric."""
    score, _ = calculate_severity_explained(normalized_event, iocs)
    return score
