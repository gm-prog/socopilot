"""Severity scoring rubric tests.

Rubric (app.services.severity module docstring): base 3; +2 single failed
login; +2 repeated failures; +1 per ip/domain/url IOC; +2 hashes; +3 only
for explicit IP threat-intelligence context; +2 suspicious keywords;
+1 unknown source. Labels: <5 low, >=5 medium, >=7 high, >=9 critical.

Key repair: a failed login no longer implies suspicious-IP evidence, and a
private/internal IP is not scored as malicious.
"""

import os

os.environ.setdefault("SECRET_KEY", "ci-test-secret-key-0123456789abcdef")
os.environ.setdefault("APP_ENV", "test")

from app.services.severity import (  # noqa: E402
    calculate_severity,
    calculate_severity_explained,
)


def _event(source="firewall", event_type="login_attempt", **payload):
    return {"source": source, "event_type": event_type, "payload": payload}


def _iocs(ips=None, domains=None, urls=None, hashes=None):
    return {
        "ips": ips or [],
        "domains": domains or [],
        "urls": urls or [],
        "hashes": hashes or [],
    }


def test_single_failed_login_known_source_ordinary_ip_is_not_critical():
    # firewall (known) + failed login + public IP: 3+2+1 = 6 (medium)
    ev = _event(source="firewall", ip="203.0.113.50", status="failed")
    score, reasons = calculate_severity_explained(ev, _iocs(ips=["203.0.113.50"]))
    assert score == 6
    assert "failed_login:+2" in reasons and "failed_login:+3" not in "".join(reasons)
    assert "ip_threat_context" not in "".join(reasons)
    assert 5 <= score <= 6  # medium band


def test_single_failed_login_unknown_source_stays_below_critical():
    ev = _event(source="local-smoke-test", ip="198.51.100.7", status="failed")
    score = calculate_severity(ev, _iocs(ips=["198.51.100.7"]))
    assert score == 7  # high at most; never critical (was 10/critical before repair)


def test_repeated_failed_logins_escalate():
    ev = _event(source="firewall", ip="203.0.113.50", status="failed", attempts=10)
    score = calculate_severity(ev, _iocs(ips=["203.0.113.50"]))
    assert score == 8  # 3+2+2+1 high


def test_repeated_failed_logins_with_bruteforce_keywords_reach_critical():
    ev = _event(
        source="firewall",
        event_type="login_attempt",
        ip="203.0.113.50",
        status="failed",
        attempts=500,
        description="brute force attack pattern",
    )
    score = calculate_severity(ev, _iocs(ips=["203.0.113.50"]))
    assert score >= 9  # critical


def test_failed_login_with_explicit_threat_intelligence_is_critical():
    ev = _event(
        source="firewall",
        ip="203.0.113.66",
        status="failed",
        threat_intel={"verdict": "malicious", "feed": "unit-test"},
    )
    score = calculate_severity(ev, _iocs(ips=["203.0.113.66"]))
    assert score >= 9  # 3+2+1+3 = 9 critical, evidence-based


def test_ordinary_successful_login_is_low():
    ev = _event(source="firewall", event_type="login_attempt", ip="203.0.113.1", status="success")
    score = calculate_severity(ev, _iocs(ips=["203.0.113.1"]))
    assert score == 4  # 3+1 low


def test_private_ip_without_malicious_context_is_not_suspicious():
    ev = _event(
        source="firewall",
        event_type="port_scan",
        ip="192.168.1.42",
        status="allowed",
    )
    score, reasons = calculate_severity_explained(ev, _iocs(ips=["192.168.1.42"]))
    assert score == 4  # 3+1 (ip presence only)
    assert "ip_threat_context" not in "".join(reasons)


def test_unknown_source_without_other_evidence_is_low():
    ev = _event(source="mystery-agent", event_type="heartbeat", status="ok")
    score = calculate_severity(ev, _iocs())
    assert score == 4  # 3+1 low


def test_label_boundaries():
    def score_for(**kw):
        return calculate_severity(kw.pop("event"), kw.pop("iocs"))

    # low/medium boundary at 5: known source + ip + url (3+1+1)
    assert score_for(event=_event(source="firewall", url="http://e.test/a"), iocs=_iocs(ips=["1.2.3.4"], urls=["http://e.test/a"])) == 5
    # medium/high boundary at 7: failed login + ip + unknown source
    assert score_for(event=_event(source="u", status="failed", ip="1.2.3.4"), iocs=_iocs(ips=["1.2.3.4"])) == 7
    # high/critical boundary at 9: failed login + ip + unknown source + hash
    assert (
        score_for(
            event=_event(source="u", status="failed", ip="1.2.3.4", file_hash="abc"),
            iocs=_iocs(ips=["1.2.3.4"], hashes=["abc"]),
        )
        == 9
    )


def test_explained_reasons_are_structured_and_complete():
    ev = _event(
        source="edr",
        ip="203.0.113.9",
        status="failed",
        attempts=3,
        threat_intel=True,
    )
    score, reasons = calculate_severity_explained(ev, _iocs(ips=["203.0.113.9"], hashes=["d41d"]))
    raw_score = 3 + 2 + 2 + 1 + 2 + 3
    assert raw_score > 10
    assert score == 10  # clamped to MAX_SEVERITY
    assert reasons == [
        "failed_login:+2",
        "repeated_failure:+2",
        "ioc_ip:+1",
        "ioc_hash:+2",
        "ip_threat_context:+3",
    ]
