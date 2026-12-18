import json
import logging
from collections import deque
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
import yaml
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserEngine
from app.models.discovery import DiscoveredEndpoint
from app.models.project import Project
from app.schemas.api_discovery import ManualEndpointItem
from app.security.target_validation import TargetValidationError, is_domain_allowed, validate_target_url
from app.services.website_analyzer import analyze_page

logger = logging.getLogger(__name__)

HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
DESTRUCTIVE_METHODS = {"DELETE"}
SENSITIVE_HEADERS = {"authorization", "cookie", "x-api-key", "proxy-authorization"}


def _resolve_ref(spec: dict[str, Any], node: Any, seen: set[str] | None = None) -> Any:
    """Resolve local JSON $ref pointers safely with cycle protection."""
    seen = seen or set()
    if isinstance(node, dict):
        if "$ref" in node and isinstance(node["$ref"], str):
            ref = node["$ref"]
            if ref in seen or not ref.startswith("#/"):
                return node
            seen = seen | {ref}
            target: Any = spec
            for part in ref[2:].split("/"):
                if isinstance(target, dict) and part in target:
                    target = target[part]
                else:
                    return node
            return _resolve_ref(spec, target, seen)
        return {k: _resolve_ref(spec, v, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_ref(spec, item, seen) for item in node]
    return node


def _infer_json_schema(value: Any) -> dict[str, Any]:
    """Infer a lightweight JSON schema structure from a concrete JSON payload."""
    if isinstance(value, dict):
        return {
            "type": "object",
            "properties": {k: _infer_json_schema(v) for k, v in value.items()},
        }
    if isinstance(value, list):
        item_schema = _infer_json_schema(value[0]) if value else {}
        return {"type": "array", "items": item_schema}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if value is None:
        return {"type": "null"}
    return {"type": "string"}


def _redact_headers(headers: dict[str, str]) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in SENSITIVE_HEADERS:
            redacted[k] = "***REDACTED***"
        else:
            redacted[k] = v
    return redacted


class ApiDiscoveryService:
    """Discovers and normalizes backend API endpoints into MySQL."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _replace_source_endpoints(
        self,
        project_id: int,
        source: str,
        items: list[dict[str, Any]],
    ) -> list[DiscoveredEndpoint]:
        self.db.query(DiscoveredEndpoint).filter(
            DiscoveredEndpoint.project_id == project_id,
            DiscoveredEndpoint.source == source,
        ).delete(synchronize_session=False)

        records: list[DiscoveredEndpoint] = []
        for item in items:
            record = DiscoveredEndpoint(project_id=project_id, source=source, **item)
            self.db.add(record)
            records.append(record)

        self.db.commit()
        for rec in records:
            self.db.refresh(rec)
        return records

    def import_openapi(
        self,
        project: Project,
        *,
        swagger_url: str | None = None,
        spec_content: str | None = None,
        allow_local: bool = False,
    ) -> list[DiscoveredEndpoint]:
        """Parse an OpenAPI 3.x or Swagger 2.0 JSON/YAML spec and store endpoints."""
        raw_text = spec_content
        if swagger_url:
            validated_url = validate_target_url(
                swagger_url,
                allowed_domains=project.allowed_domains,
                allow_local=allow_local,
            )
            with httpx.Client(timeout=15.0, follow_redirects=False) as client:
                resp = client.get(validated_url)
                resp.raise_for_status()
                raw_text = resp.text

        if not raw_text or not raw_text.strip():
            raise ValueError("Either swagger_url or spec_content must be provided.")

        try:
            spec = json.loads(raw_text)
        except json.JSONDecodeError:
            spec = yaml.safe_load(raw_text)

        if not isinstance(spec, dict) or "paths" not in spec:
            raise ValueError("Invalid OpenAPI/Swagger specification: missing 'paths'.")

        base_url = self._resolve_openapi_base_url(spec, project)
        global_security = bool(spec.get("security"))
        paths: dict[str, Any] = spec.get("paths") or {}

        extracted: list[dict[str, Any]] = []
        for path, path_item in paths.items():
            if not isinstance(path_item, dict):
                continue
            path_params = path_item.get("parameters") or []
            for method_key, operation in path_item.items():
                method = method_key.upper()
                if method not in HTTP_METHODS or not isinstance(operation, dict):
                    continue

                op_params = [_resolve_ref(spec, p) for p in (path_params + (operation.get("parameters") or []))]
                req_schema: dict[str, Any] = {"parameters": []}
                for p in op_params:
                    if not isinstance(p, dict):
                        continue
                    if p.get("in") == "body" and "schema" in p:
                        req_schema["body"] = _resolve_ref(spec, p["schema"])
                    else:
                        req_schema["parameters"].append(
                            {
                                "name": p.get("name"),
                                "in": p.get("in"),
                                "required": bool(p.get("required", False)),
                                "schema": p.get("schema") or {"type": p.get("type", "string")},
                            }
                        )

                # OpenAPI 3.x requestBody
                if "requestBody" in operation and isinstance(operation["requestBody"], dict):
                    rb = _resolve_ref(spec, operation["requestBody"])
                    content = rb.get("content") or {}
                    json_media = content.get("application/json") or next(iter(content.values()), None)
                    if isinstance(json_media, dict) and "schema" in json_media:
                        req_schema["body"] = json_media["schema"]

                # Responses
                resp_schema: dict[str, Any] = {}
                for status_code, resp_obj in (operation.get("responses") or {}).items():
                    resolved_resp = _resolve_ref(spec, resp_obj)
                    if not isinstance(resolved_resp, dict):
                        continue
                    content = resolved_resp.get("content") or {}
                    json_media = content.get("application/json") or next(iter(content.values()), None)
                    if isinstance(json_media, dict) and "schema" in json_media:
                        resp_schema[str(status_code)] = json_media["schema"]
                    elif "schema" in resolved_resp:
                        resp_schema[str(status_code)] = resolved_resp["schema"]

                if "security" in operation:
                    auth_required = bool(operation["security"])
                else:
                    auth_required = global_security

                full_url = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
                extracted.append(
                    {
                        "method": method,
                        "path": path,
                        "full_url": full_url[:1024],
                        "summary": (operation.get("summary") or operation.get("operationId") or "")[:255] or None,
                        "auth_required": auth_required,
                        "is_destructive": method in DESTRUCTIVE_METHODS,
                        "request_schema": req_schema if (req_schema["parameters"] or "body" in req_schema) else None,
                        "response_schema": resp_schema or None,
                        "headers_template": None,
                    }
                )

        return self._replace_source_endpoints(project.id, "openapi", extracted)

    def _resolve_openapi_base_url(self, spec: dict[str, Any], project: Project) -> str:
        if project.api_base_url:
            return project.api_base_url
        servers = spec.get("servers")
        if isinstance(servers, list) and servers and isinstance(servers[0], dict):
            url = servers[0].get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                return url
        if "host" in spec:
            schemes = spec.get("schemes") or ["https"]
            base_path = spec.get("basePath") or ""
            return f"{schemes[0]}://{spec['host']}{base_path}"
        return project.base_url

    def import_postman(
        self,
        project: Project,
        collection_json: dict[str, Any],
    ) -> list[DiscoveredEndpoint]:
        """Parse a Postman Collection v2.1 JSON object and store endpoints."""
        if not isinstance(collection_json, dict) or "item" not in collection_json:
            raise ValueError("Invalid Postman collection: missing 'item'.")

        collection_auth = collection_json.get("auth")
        has_collection_auth = bool(
            isinstance(collection_auth, dict) and collection_auth.get("type") not in (None, "noauth")
        )
        base_url = (project.api_base_url or project.base_url).rstrip("/")

        extracted: list[dict[str, Any]] = []
        self._walk_postman_items(
            collection_json.get("item") or [],
            base_url=base_url,
            parent_auth=has_collection_auth,
            out=extracted,
        )
        return self._replace_source_endpoints(project.id, "postman", extracted)

    def _walk_postman_items(
        self,
        items: list[Any],
        *,
        base_url: str,
        parent_auth: bool,
        out: list[dict[str, Any]],
    ) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            if "item" in item and isinstance(item["item"], list):
                folder_auth = item.get("auth")
                next_auth = parent_auth
                if isinstance(folder_auth, dict):
                    next_auth = folder_auth.get("type") not in (None, "noauth")
                self._walk_postman_items(
                    item["item"], base_url=base_url, parent_auth=next_auth, out=out
                )
                continue

            req = item.get("request")
            if not isinstance(req, dict):
                continue

            method = str(req.get("method", "GET")).upper()
            if method not in HTTP_METHODS:
                continue

            raw_url = req.get("url")
            full_url, path, query_params = self._parse_postman_url(raw_url, base_url)

            req_headers: dict[str, str] = {}
            for h in req.get("header") or []:
                if isinstance(h, dict) and h.get("key") and not h.get("disabled"):
                    req_headers[str(h["key"])] = str(h.get("value", ""))

            req_auth = req.get("auth")
            if isinstance(req_auth, dict):
                auth_required = req_auth.get("type") not in (None, "noauth")
            else:
                auth_required = parent_auth or any(
                    k.lower() in {"authorization", "x-api-key"} for k in req_headers
                )

            req_schema: dict[str, Any] = {}
            if query_params:
                req_schema["parameters"] = [
                    {"name": k, "in": "query", "required": False, "schema": {"type": "string"}}
                    for k in query_params
                ]

            body = req.get("body")
            if isinstance(body, dict) and body.get("mode") == "raw" and body.get("raw"):
                try:
                    parsed_body = json.loads(body["raw"])
                    req_schema["body"] = _infer_json_schema(parsed_body)
                except json.JSONDecodeError:
                    req_schema["body"] = {"type": "string"}
            elif isinstance(body, dict) and body.get("mode") in {"urlencoded", "formdata"}:
                fields = body.get(body["mode"]) or []
                req_schema["body"] = {
                    "type": "object",
                    "properties": {
                        f["key"]: {"type": "string"}
                        for f in fields
                        if isinstance(f, dict) and f.get("key")
                    },
                }

            out.append(
                {
                    "method": method,
                    "path": path[:512],
                    "full_url": full_url[:1024],
                    "summary": str(item.get("name", ""))[:255] or None,
                    "auth_required": auth_required,
                    "is_destructive": method in DESTRUCTIVE_METHODS,
                    "request_schema": req_schema or None,
                    "response_schema": None,
                    "headers_template": _redact_headers(req_headers) if req_headers else None,
                }
            )

    def _parse_postman_url(self, raw_url: Any, base_url: str) -> tuple[str, str, list[str]]:
        if isinstance(raw_url, str):
            url_str = raw_url.replace("{{baseUrl}}", base_url).replace("{{base_url}}", base_url)
            parsed = urlparse(url_str)
            path = parsed.path or "/"
            query_keys = list(parse_qs(parsed.query).keys())
            full = url_str if parsed.scheme else urljoin(base_url + "/", path.lstrip("/"))
            return full, path, query_keys

        if isinstance(raw_url, dict):
            if isinstance(raw_url.get("raw"), str):
                return self._parse_postman_url(raw_url["raw"], base_url)
            parts = raw_url.get("path") or []
            path = "/" + "/".join(str(p).lstrip("/") for p in parts)
            query_keys = [
                str(q["key"]) for q in (raw_url.get("query") or []) if isinstance(q, dict) and q.get("key")
            ]
            full = urljoin(base_url + "/", path.lstrip("/"))
            return full, path, query_keys

        return base_url, "/", []

    def capture_browser_network(
        self,
        project: Project,
        *,
        start_url: str | None = None,
        max_depth: int = 1,
        max_pages: int = 10,
        timeout_ms: int = 15000,
        allow_local: bool = False,
        progress_cb: Callable[[int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[DiscoveredEndpoint]:
        """Navigate authorized routes with Playwright and capture XHR/fetch API calls.

        When cancelled, or when no page opens, the endpoints of the last capture are kept.
        """
        seed_url = validate_target_url(
            start_url or project.base_url,
            allowed_domains=project.allowed_domains,
            allow_local=allow_local,
        )

        captured: dict[tuple[str, str], dict[str, Any]] = {}
        visited: set[str] = set()
        opened = 0
        queue: deque[tuple[str, int]] = deque([(seed_url, 0)])

        with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=timeout_ms) as engine:
            context = engine.new_context(timeout_ms=timeout_ms)
            page = engine.new_page(context)

            def on_response(response) -> None:
                req = response.request
                if req.resource_type not in {"xhr", "fetch"}:
                    return
                req_url = req.url
                parsed = urlparse(req_url)
                host = (parsed.hostname or "").lower()
                if not is_domain_allowed(host, project.allowed_domains):
                    return

                method = req.method.upper()
                if method not in HTTP_METHODS:
                    return
                path = parsed.path or "/"
                key = (method, path)

                req_headers = req.headers or {}
                auth_required = (
                    any(h.lower() in {"authorization", "x-api-key"} for h in req_headers)
                    or response.status in (401, 403)
                )

                req_schema: dict[str, Any] = {}
                if parsed.query:
                    req_schema["parameters"] = [
                        {"name": k, "in": "query", "required": False, "schema": {"type": "string"}}
                        for k in parse_qs(parsed.query).keys()
                    ]
                if req.post_data:
                    try:
                        req_schema["body"] = _infer_json_schema(json.loads(req.post_data))
                    except Exception:
                        req_schema["body"] = {"type": "string"}

                resp_schema: dict[str, Any] | None = None
                content_type = (response.headers or {}).get("content-type", "")
                if "application/json" in content_type.lower():
                    try:
                        resp_schema = {str(response.status): _infer_json_schema(response.json())}
                    except Exception:
                        resp_schema = None

                captured[key] = {
                    "method": method,
                    "path": path[:512],
                    "full_url": req_url[:1024],
                    "summary": f"Captured {req.resource_type} request",
                    "auth_required": auth_required,
                    "is_destructive": method in DESTRUCTIVE_METHODS,
                    "request_schema": req_schema or None,
                    "response_schema": resp_schema,
                    "headers_template": _redact_headers(req_headers) if req_headers else None,
                }

            page.on("response", on_response)

            while queue and len(visited) < max_pages:
                current_url, depth = queue.popleft()
                if current_url in visited:
                    continue
                if cancel_check and cancel_check():
                    return []
                visited.add(current_url)
                if progress_cb:
                    progress_cb(
                        10 + int(80 * (len(visited) - 1) / max_pages),
                        f"Opening page {len(visited)} ({len(captured)} API(s) found): {current_url[:100]}",
                    )

                try:
                    validate_target_url(
                        current_url,
                        allowed_domains=project.allowed_domains,
                        allow_local=allow_local,
                    )
                    response = page.goto(current_url, wait_until="load", timeout=timeout_ms)
                    opened += 1
                    try:
                        page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 8000))
                    except PlaywrightTimeoutError:
                        pass  # the page keeps asking for new data; its first requests were captured
                    http_status = response.status if response else None
                    snapshot = analyze_page(page, http_status)
                    if depth < max_depth:
                        for link in snapshot.navigation_links:
                            if link not in visited:
                                host = (urlparse(link).hostname or "").lower()
                                if is_domain_allowed(host, project.allowed_domains):
                                    queue.append((link, depth + 1))
                except TargetValidationError:
                    logger.info("Skipped disallowed URL during network capture: %s", current_url)
                except Exception:
                    logger.warning("Network capture navigation issue on %s", current_url, exc_info=True)

        if opened == 0:
            raise ValueError(f"The website could not be opened: {seed_url}")
        return self._replace_source_endpoints(project.id, "browser_network", list(captured.values()))

    def add_manual_endpoints(
        self,
        project: Project,
        endpoints: list[ManualEndpointItem],
    ) -> list[DiscoveredEndpoint]:
        """Store manually provided API endpoints."""
        base_url = (project.api_base_url or project.base_url).rstrip("/")
        records: list[DiscoveredEndpoint] = []
        for item in endpoints:
            full_url = item.full_url or urljoin(base_url + "/", item.path.lstrip("/"))
            record = DiscoveredEndpoint(
                project_id=project.id,
                source="manual",
                method=item.method,
                path=item.path[:512],
                full_url=full_url[:1024],
                summary=item.summary,
                auth_required=item.auth_required,
                is_destructive=item.method in DESTRUCTIVE_METHODS,
                request_schema=item.request_schema,
                response_schema=item.response_schema,
                headers_template=item.headers_template,
            )
            self.db.add(record)
            records.append(record)

        self.db.commit()
        for rec in records:
            self.db.refresh(rec)
        return records
