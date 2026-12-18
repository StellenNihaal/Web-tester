import re
import time
import weakref
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import is_domain_allowed

_ANALYTICS_AND_WIDGET_DOMAINS = (
    "analytics.google.com",
    "google-analytics.com",
    "googletagmanager.com",
    "clarity.ms",
    "doubleclick.net",
    "facebook.net",
    "connect.facebook.net",
    "hotjar.com",
    "segment.io",
    "mixpanel.com",
    "sentry.io",
    "recaptcha.net",
    "gstatic.com",
    "stripe.com",
    "stripe.network",
)
_OPTIONAL_ASSET_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".woff", ".woff2")
_THIRD_PARTY_CONSOLE_NOISE = (
    "requeststorageaccess: permission denied",
    "recaptcha timeout",
    "grecaptcha",
    "third-party cookie",
)
# Notes the browser writes about a page's own security settings. Nothing was blocked and nothing broke.
_BROWSER_NOTICES = (
    "is ignored when delivered in a report-only policy",
    "is ignored when delivered via a <meta> element",
    "was delivered in report-only mode, but does not specify",
    "[report only]",
)

# The browser refused a style file (the server sent a web page instead of CSS). The page may look wrong, but
# nothing the test does is stopped by it: it is reported to the developers, it does not fail the test.
_STYLE_FILE_REFUSALS = ("refused to apply style from",)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_analytics_host(host: str) -> bool:
    h = host.lower().strip(".")
    return any(h == d or h.endswith(f".{d}") for d in _ANALYTICS_AND_WIDGET_DOMAINS)


_STACK_FRAME_RE = re.compile(
    r"(?:at\s+.*?\(|@)?(https?://[^\s():]+):(\d+):(\d+)\)?"
)


def _parse_js_location_from_stack(
    stack: str | None,
) -> tuple[str | None, int | None, int | None]:
    """Extract (source_file_url, line_number, column_number) from a JS stack trace."""
    if not stack:
        return None, None, None
    match = _STACK_FRAME_RE.search(stack)
    if not match:
        return None, None, None
    try:
        return match.group(1), int(match.group(2)), int(match.group(3))
    except Exception:
        return match.group(1), None, None


def classify_console_error(
    message: str,
    *,
    page_url: str = "",
    location_url: str = "",
    stack: str | None = None,
    line_number: int | None = None,
    column_number: int | None = None,
    is_pageerror: bool = False,
    allowed_domains: list[str] | None = None,
    test_case_id: int | None = None,
) -> dict[str, Any]:
    """Classify a browser console or uncaught pageerror by source, attribution, location, and relevance."""
    clean_message = str(redact_sensitive_data(message or ""))
    clean_stack = str(redact_sensitive_data(stack)) if stack else None
    clean_page_url = redact_url(page_url) if page_url else ""
    clean_loc_url = redact_url(location_url) if location_url else ""

    low = clean_message.lower()
    if not clean_loc_url and clean_stack:
        parsed_loc, parsed_line, parsed_col = _parse_js_location_from_stack(clean_stack)
        if parsed_loc:
            clean_loc_url = redact_url(parsed_loc)
        if line_number is None:
            line_number = parsed_line
        if column_number is None:
            column_number = parsed_col

    loc_host = (urlparse(clean_loc_url).hostname or "").lower() if clean_loc_url else ""

    is_third_party_noise = any(p in low for p in _THIRD_PARTY_CONSOLE_NOISE)
    if not is_third_party_noise and loc_host:
        if _is_analytics_host(loc_host):
            is_third_party_noise = True
        elif allowed_domains and not is_domain_allowed(loc_host, allowed_domains):
            is_third_party_noise = True

    if is_third_party_noise:
        attribution = "THIRD_PARTY"
        source = "third_party"
    elif loc_host and allowed_domains and is_domain_allowed(loc_host, allowed_domains):
        attribution = "FIRST_PARTY"
        source = "first_party"
    elif loc_host and _is_analytics_host(loc_host):
        attribution = "THIRD_PARTY"
        source = "third_party"
    elif loc_host and allowed_domains:
        attribution = "THIRD_PARTY"
        source = "third_party"
    else:
        attribution = "UNKNOWN"
        source = "first_party"

    if "failed to load resource:" in low:
        relevance = "network_resource_duplicate"
    elif is_third_party_noise or attribution == "THIRD_PARTY":
        relevance = "third_party_noise"
    elif not is_pageerror and any(p in low for p in _BROWSER_NOTICES):
        relevance = "browser_notice"
    elif not is_pageerror and any(p in low for p in _STYLE_FILE_REFUSALS):
        relevance = "page_asset_problem"
    else:
        relevance = "blocking_app_error"

    return {
        "timestamp": _utc_iso(),
        "test_case_id": test_case_id,
        "url": clean_page_url,
        "location_url": clean_loc_url or None,
        "source_file": clean_loc_url or None,
        "line_number": line_number,
        "column_number": column_number,
        "stack": clean_stack[:2000] if clean_stack else None,
        "source": source,
        "attribution": attribution,
        "relevance": relevance,
        "is_pageerror": is_pageerror,
        "message": clean_message,
        "occurrences": 1,
    }


def classify_network_error(
    url: str,
    *,
    status: int | None = None,
    failure: str | None = None,
    resource_type: str = "",
    allowed_domains: list[str] | None = None,
    test_case_id: int | None = None,
) -> dict[str, Any]:
    """Classify a failed HTTP response or aborted network request by source, attribution, and relevance."""
    clean_url = redact_url(url)
    host = (urlparse(clean_url).hostname or "").lower()
    path_low = (urlparse(clean_url).path or "").lower()
    fail_low = (failure or "").lower()
    is_first_party = bool(host and allowed_domains and is_domain_allowed(host, allowed_domains))
    is_analytics = bool(host and _is_analytics_host(host))
    is_optional_asset = (
        resource_type in ("image", "media", "font")
        or any(path_low.endswith(ext) for ext in _OPTIONAL_ASSET_EXTENSIONS)
    )

    if not host:
        source = "unknown"
        attribution = "UNKNOWN"
        relevance = "relevant_http_error" if (status is not None and status >= 400) else "third_party_noise"
    elif is_analytics or ("err_aborted" in fail_low and not is_first_party):
        source = "analytics" if is_analytics else "third_party"
        attribution = "THIRD_PARTY"
        relevance = "third_party_noise"
    elif is_optional_asset and (
        "err_blocked_by_orb" in fail_low
        or "err_aborted" in fail_low
        or not is_first_party
    ):
        source = "optional_asset" if is_first_party else "third_party"
        attribution = "FIRST_PARTY" if is_first_party else "THIRD_PARTY"
        relevance = "optional_asset_noise"
    elif not is_first_party and allowed_domains:
        source = "third_party"
        attribution = "THIRD_PARTY"
        relevance = "third_party_noise"
    elif status is not None and status >= 400:
        source = "first_party" if is_first_party else "unknown"
        attribution = "FIRST_PARTY" if is_first_party else "UNKNOWN"
        relevance = "relevant_http_error"
    elif "err_aborted" in fail_low and resource_type not in ("document", "xhr", "fetch"):
        source = "first_party"
        attribution = "FIRST_PARTY"
        relevance = "optional_asset_noise"
    else:
        source = "first_party" if is_first_party else "unknown"
        attribution = "FIRST_PARTY" if is_first_party else "UNKNOWN"
        relevance = "relevant_http_error"

    entry: dict[str, Any] = {
        "timestamp": _utc_iso(),
        "test_case_id": test_case_id,
        "url": clean_url,
        "resource_type": resource_type or None,
        "source": source,
        "attribution": attribution,
        "relevance": relevance,
        "occurrences": 1,
    }
    if status is not None:
        entry["status"] = status
    if failure is not None:
        entry["failure"] = failure
    return entry


class TelemetryCollector:
    """Deduplicating collector for console and network errors scoped to a test case."""

    def __init__(
        self,
        *,
        allowed_domains: list[str] | None = None,
        test_case_id: int | None = None,
    ) -> None:
        self.allowed_domains = allowed_domains or []
        self.test_case_id = test_case_id
        self.console_errors: list[dict[str, Any]] = []
        self.network_errors: list[dict[str, Any]] = []
        self._console_index: dict[tuple[str, str], int] = {}
        self._network_index: dict[tuple[str, int | None, str | None], int] = {}
        self._req_seq: int = 0
        self._req_ids: weakref.WeakKeyDictionary[Any, str] = weakref.WeakKeyDictionary()
        self._req_fallback_ids: dict[int, str] = {}

    def get_request_id(self, req: Any) -> str:
        """Return a durable, monotonic capture ID for a Playwright Request across all callbacks."""
        if req is None:
            self._req_seq += 1
            return f"req_{self._req_seq:06d}"
        try:
            existing = self._req_ids.get(req)
            if existing is not None:
                return existing
            self._req_seq += 1
            cid = f"req_{self._req_seq:06d}"
            self._req_ids[req] = cid
            return cid
        except TypeError:
            obj_key = id(req)
            if obj_key not in self._req_fallback_ids:
                self._req_seq += 1
                self._req_fallback_ids[obj_key] = f"req_{self._req_seq:06d}"
            return self._req_fallback_ids[obj_key]

    def record_console(
        self,
        message: str,
        *,
        page_url: str = "",
        location_url: str = "",
        stack: str | None = None,
        line_number: int | None = None,
        column_number: int | None = None,
        is_pageerror: bool = False,
    ) -> None:
        key = (message, page_url)
        if key in self._console_index:
            idx = self._console_index[key]
            existing = self.console_errors[idx]
            existing["occurrences"] += 1
            if stack and not existing.get("stack"):
                existing["stack"] = stack[:2000]
            if location_url and not existing.get("location_url"):
                existing["location_url"] = location_url
                existing["source_file"] = location_url
            if line_number is not None and existing.get("line_number") is None:
                existing["line_number"] = line_number
            if column_number is not None and existing.get("column_number") is None:
                existing["column_number"] = column_number
            return
        entry = classify_console_error(
            message,
            page_url=page_url,
            location_url=location_url,
            stack=stack,
            line_number=line_number,
            column_number=column_number,
            is_pageerror=is_pageerror,
            allowed_domains=self.allowed_domains,
            test_case_id=self.test_case_id,
        )
        entry["_ts"] = time.monotonic()
        self._console_index[key] = len(self.console_errors)
        self.console_errors.append(entry)

    def record_network(
        self,
        url: str,
        *,
        status: int | None = None,
        failure: str | None = None,
        resource_type: str = "",
        request_id: str | None = None,
    ) -> None:
        key = (url, status, failure)
        if key in self._network_index:
            idx = self._network_index[key]
            self.network_errors[idx]["occurrences"] += 1
            if request_id and not self.network_errors[idx].get("request_id"):
                self.network_errors[idx]["request_id"] = request_id
            return
        entry = classify_network_error(
            url,
            status=status,
            failure=failure,
            resource_type=resource_type,
            allowed_domains=self.allowed_domains,
            test_case_id=self.test_case_id,
        )
        if request_id:
            entry["request_id"] = request_id
        self._network_index[key] = len(self.network_errors)
        self.network_errors.append(entry)


def _attribute_url(url: str, allowed_domains: list[str] | None) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return "UNKNOWN"
    if _is_analytics_host(host):
        return "THIRD_PARTY"
    if allowed_domains:
        return "FIRST_PARTY" if is_domain_allowed(host, allowed_domains) else "THIRD_PARTY"
    return "UNKNOWN"


def _match_response_for_request(
    req: dict[str, Any],
    responses_log: list[dict[str, Any]],
    used_resp_indices: set[int],
) -> dict[str, Any]:
    """Match a captured request to its own response using request_id first, then (method, url, rtype, timing)."""
    req_id = req.get("request_id")
    if req_id:
        for idx, resp in enumerate(responses_log):
            if idx not in used_resp_indices and resp.get("request_id") == req_id:
                used_resp_indices.add(idx)
                return resp

    req_url = redact_url(str(req.get("url") or ""))
    req_method = str(req.get("method") or "").upper()
    req_rtype = str(req.get("resource_type") or "")
    req_ts = req.get("_ts")

    best_idx: int | None = None
    best_delta = float("inf")
    for idx, resp in enumerate(responses_log):
        if idx in used_resp_indices:
            continue
        if resp.get("request_id") and req_id and resp.get("request_id") != req_id:
            continue
        resp_url = redact_url(str(resp.get("url") or ""))
        if resp_url != req_url:
            continue
        resp_method = str(resp.get("method") or "").upper()
        if resp_method and req_method and resp_method != req_method:
            continue
        resp_rtype = str(resp.get("resource_type") or "")
        if resp_rtype and req_rtype and resp_rtype != req_rtype:
            continue
        resp_ts = resp.get("_ts")
        if req_ts is not None and resp_ts is not None:
            delta = resp_ts - req_ts
            if delta < -0.05:
                continue
            if delta < best_delta:
                best_delta = delta
                best_idx = idx
        elif best_idx is None:
            best_idx = idx

    if best_idx is not None:
        used_resp_indices.add(best_idx)
        return responses_log[best_idx]
    return {}


def _match_network_error_for_request(
    req: dict[str, Any],
    network_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    req_id = req.get("request_id")
    if req_id:
        for ne in network_errors:
            if ne.get("relevance") == "relevant_http_error" and ne.get("request_id") == req_id:
                return ne
    req_url = redact_url(str(req.get("url") or ""))
    req_rtype = str(req.get("resource_type") or "")
    for ne in network_errors:
        if ne.get("relevance") != "relevant_http_error":
            continue
        if redact_url(str(ne.get("url") or "")) != req_url:
            continue
        ne_rtype = str(ne.get("resource_type") or "")
        if ne_rtype and req_rtype and ne_rtype != req_rtype:
            continue
        return ne
    return {}


def correlate_js_errors_with_api_requests(
    console_errors: list[dict[str, Any]],
    requests_log: list[dict[str, Any]],
    responses_log: list[dict[str, Any]],
    network_errors: list[dict[str, Any]],
    *,
    allowed_domains: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Evidence-based correlation between failed/relevant xhr/fetch API requests and JS errors.

    Never correlates HTTP 200/204 requests alone, Google Analytics/Ads/DoubleClick trackers,
    UNKNOWN-origin requests as first-party evidence, or requests lacking timing/context evidence.
    """
    if not console_errors:
        return console_errors

    used_resp_indices: set[int] = set()
    api_candidates: list[dict[str, Any]] = []
    for req_idx, req in enumerate(requests_log):
        if req.get("resource_type") not in ("xhr", "fetch"):
            continue
        u = redact_url(str(req.get("url") or ""))
        resp = _match_response_for_request(req, responses_log, used_resp_indices)
        ne = _match_network_error_for_request(req, network_errors)
        status = resp.get("status") if resp.get("status") is not None else ne.get("status")
        failure = ne.get("failure")
        host = (urlparse(u).hostname or "").lower()
        attribution = _attribute_url(u, allowed_domains)
        is_failed = bool((status is not None and status >= 400) or failure)
        api_candidates.append(
            {
                "capture_key": str(req.get("request_id") or f"req_{req_idx}"),
                "method": req.get("method"),
                "url": u,
                "resource_type": req.get("resource_type"),
                "status": status,
                "failed": is_failed,
                "failure": failure,
                "attribution": attribution,
                "is_analytics": bool(host and _is_analytics_host(host)),
                "content_type": resp.get("content_type"),
                "timestamp": req.get("timestamp"),
                "_ts": req.get("_ts"),
            }
        )

    for err in console_errors:
        if not isinstance(err, dict):
            continue
        err_ts = err.get("_ts")
        stack_low = str(err.get("stack") or "").lower()
        msg_low = str(err.get("message") or "").lower()
        is_data_undefined_err = any(
            kw in msg_low for kw in ("undefined", "null", "data", "json", "fetch", "axios", "xhr")
        )
        matched: list[dict[str, Any]] = []
        for cand in api_candidates:
            # Never correlate analytics/tracking requests or successful 2xx/3xx requests alone
            if cand["is_analytics"] or not cand["failed"]:
                continue

            c_ts = cand.get("_ts")
            within_window = (
                err_ts is not None
                and c_ts is not None
                and -0.5 <= (err_ts - c_ts) <= 5.0
            )
            url_mentioned = bool(
                cand["url"] and (cand["url"].lower() in stack_low or cand["url"].lower() in msg_low)
            )
            # Only FIRST_PARTY requests qualify as confirmed first-party API evidence
            is_first_party = cand["attribution"] == "FIRST_PARTY"

            if url_mentioned or (is_first_party and (within_window or (err_ts is None and is_data_undefined_err))):
                if url_mentioned and within_window and is_first_party:
                    confidence = "HIGH"
                elif is_first_party and (within_window or url_mentioned) and is_data_undefined_err:
                    confidence = "HIGH"
                elif is_first_party and (within_window or is_data_undefined_err):
                    confidence = "MEDIUM"
                else:
                    confidence = "LOW"
                cleaned = {
                    k: v
                    for k, v in cand.items()
                    if k not in ("_ts", "is_analytics")
                }
                cleaned["correlation_status"] = "CORRELATED"
                cleaned["correlation_confidence"] = confidence
                matched.append(cleaned)
        if matched:
            err["correlated_api_requests"] = matched[:10]
        err.pop("_ts", None)

    return console_errors


def compute_evidence_counts(
    console_errors: list[Any],
    captured_requests: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Compute consistent unique/occurrence JS error counts, origin breakdowns, and API correlation counts."""
    unique_js_errors = len(console_errors)
    total_js_error_occurrences = 0
    first_party_error_count = 0
    third_party_error_count = 0
    unknown_origin_error_count = 0
    correlated_capture_keys: set[str] = set()
    correlated_fallback_pairs: set[tuple[str | None, str, str | None]] = set()

    for err in console_errors:
        if isinstance(err, dict):
            occ = int(err.get("occurrences") or 1)
            total_js_error_occurrences += occ
            attr = str(err.get("attribution") or "").upper()
            if not attr:
                src = str(err.get("source") or "").lower()
                if src == "first_party":
                    attr = "FIRST_PARTY"
                elif src in ("third_party", "analytics", "optional_asset"):
                    attr = "THIRD_PARTY"
                else:
                    attr = "UNKNOWN"
            if attr == "FIRST_PARTY":
                first_party_error_count += occ
            elif attr == "THIRD_PARTY":
                third_party_error_count += occ
            else:
                unknown_origin_error_count += occ
            for api in err.get("correlated_api_requests") or []:
                if not isinstance(api, dict):
                    continue
                ckey = api.get("capture_key")
                if ckey:
                    correlated_capture_keys.add(str(ckey))
                elif api.get("url"):
                    correlated_fallback_pairs.add(
                        (api.get("method"), str(api["url"]), api.get("timestamp"))
                    )
        else:
            total_js_error_occurrences += 1
            unknown_origin_error_count += 1

    api_reqs = [
        r for r in (captured_requests or [])
        if isinstance(r, dict) and r.get("resource_type") in ("xhr", "fetch")
    ]
    correlated_api_count = 0
    for idx, req in enumerate(api_reqs):
        ckey = str(req.get("request_id") or f"req_{idx}")
        pair = (req.get("method"), str(req.get("url") or ""), req.get("timestamp"))
        if ckey in correlated_capture_keys or pair in correlated_fallback_pairs:
            correlated_api_count += 1
    uncorrelated_api_count = max(0, len(api_reqs) - correlated_api_count)

    return {
        "unique_js_errors": unique_js_errors,
        "total_js_error_occurrences": total_js_error_occurrences,
        "first_party_error_count": first_party_error_count,
        "third_party_error_count": third_party_error_count,
        "unknown_origin_error_count": unknown_origin_error_count,
        "correlated_api_request_count": correlated_api_count,
        "uncorrelated_api_request_count": uncorrelated_api_count,
    }


def evaluate_js_error_impact(
    console_errors: list[Any],
    network_errors: list[dict[str, Any]],
    *,
    steps_succeeded: bool,
    has_functional_failure: bool,
) -> dict[str, Any]:
    """Determine whether first-party JS errors have established application impact.

    Prevents classifying uncorroborated console errors as CONFIRMED_BUG when all
    functional steps passed and no correlated API failure occurred.
    """
    first_party_js = [
        e
        for e in (console_errors or [])
        if isinstance(e, dict)
        and e.get("source") in ("first_party", "unknown")
        and e.get("relevance") == "blocking_app_error"
    ]
    reproduction_count = sum(int(e.get("occurrences") or 1) for e in first_party_js)
    has_stack_or_location = any(
        bool(e.get("stack") or e.get("location_url") or e.get("source_file"))
        for e in first_party_js
    )
    correlated_failed_apis = [
        api
        for e in first_party_js
        for api in (e.get("correlated_api_requests") or [])
        if isinstance(api, dict) and api.get("failed")
    ]
    first_party_http_errors = [
        ne
        for ne in (network_errors or [])
        if isinstance(ne, dict)
        and ne.get("attribution", "FIRST_PARTY" if ne.get("source") == "first_party" else "UNKNOWN") == "FIRST_PARTY"
        and ne.get("relevance") == "relevant_http_error"
        # Cancelled because the browser went to another page; the website did nothing wrong.
        and "err_aborted" not in str(ne.get("failure") or "").lower()
    ]
    has_failed_api = bool(correlated_failed_apis or first_party_http_errors)
    has_impact = bool(has_functional_failure or not steps_succeeded or has_failed_api)

    if not first_party_js:
        return {
            # A failed check alone can just as well be a mistake in the test.
            "classification": "CONFIRMED_BUG" if has_failed_api else "POTENTIAL_BUG" if has_impact else "INCONCLUSIVE",
            "confidence": "high" if has_failed_api else "low",
            "reproduction_count": 0,
            "has_functional_impact": has_impact,
            "has_failed_api_correlation": has_failed_api,
            "evidence_summary": (
                "Functional or API failure detected without first-party JS console errors."
                if has_impact
                else "No first-party JS errors or functional impact recorded."
            ),
        }

    if has_impact:
        reasons: list[str] = []
        if has_functional_failure or not steps_succeeded:
            reasons.append("functional test step/assertion failed")
        if has_failed_api:
            reasons.append("correlated first-party API/HTTP failure observed")
        confidence = "high" if (has_stack_or_location and (has_failed_api or has_functional_failure)) else "medium"
        return {
            "classification": "CONFIRMED_BUG",
            "confidence": confidence,
            "reproduction_count": reproduction_count,
            "has_functional_impact": True,
            "has_failed_api_correlation": has_failed_api,
            "evidence_summary": (
                f"First-party JS error(s) ({reproduction_count} occurrence(s)) with established impact: "
                + "; ".join(reasons)
                + "."
            ),
        }

    return {
        "classification": "INCONCLUSIVE",
        "confidence": "low",
        "reproduction_count": reproduction_count,
        "has_functional_impact": False,
        "has_failed_api_correlation": False,
        "evidence_summary": (
            f"First-party JS error(s) detected ({reproduction_count} occurrence(s)), "
            "but all functional test steps passed and no failed API request could be correlated."
        ),
    }
