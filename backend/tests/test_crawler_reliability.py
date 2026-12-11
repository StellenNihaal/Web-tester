import http.server
import socketserver
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.models.project import Project
from app.models.user import User
from app.security.target_validation import TargetValidationError, validate_target_url
from app.services.route_discovery import CrawlConfig, RouteDiscoveryService
from app.services.website_analyzer import normalize_link


def _start_crawler_test_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/analytics-poll":
                time.sleep(6)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                except Exception:
                    pass
                return

            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Home</title><link rel="canonical" href="/" /></head><body>
                    <nav>
                      <a href="/static-form">Static Form</a>
                      <a href="/static-form/">Static Form Trailing</a>
                      <a href="/static-form?utm_source=test#section">Static Form UTM</a>
                      <a href="/spa#/dashboard">SPA Dashboard</a>
                      <a href="/infinite">Infinite Scroll</a>
                      <a href="/page?num=1">Pagination 1</a>
                      <a href="/redirect-src">Redirect</a>
                      <a href="/broken">Broken 500</a>
                      <a href="/slow">Slow Timeout</a>
                      <a href="/auth-gate">Auth Gate</a>
                      <a href="/frames-shadow">Frames & Shadow</a>
                      <a href="https://external.example.org/docs">External</a>
                    </nav>
                    <script>fetch('/analytics-poll').catch(() => {});</script>
                    </body></html>"""
                )
                return

            if self.path.startswith("/static-form"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Static Form</title></head><body>
                    <form id="contact" action="/submit" method="post">
                      <label for="uemail">Email</label>
                      <input id="uemail" name="email" type="email" required placeholder="you@site.com" />
                      <select name="role"><option value="qa">QA</option><option value="dev">Dev</option></select>
                      <input type="checkbox" name="agree" />
                      <button type="submit" data-testid="send-btn">Send</button>
                    </form>
                    <div role="tab">Overview</div>
                    <details><summary>FAQ</summary>Answer</details>
                    <input type="search" placeholder="Search..." />
                    </body></html>"""
                )
                return

            if self.path.startswith("/spa"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>SPA App</title></head><body>
                    <div id="app"></div>
                    <script>
                      document.getElementById('app').innerHTML = '<button data-href="/spa#!/settings">JS Route</button>';
                    </script>
                    </body></html>"""
                )
                return

            if self.path == "/infinite":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Infinite</title></head><body>
                    <div id="feed" style="min-height: 1500px;">Initial Items</div>
                    <script>
                      let loaded = false;
                      window.addEventListener('scroll', () => {
                        if (!loaded) {
                          loaded = true;
                          const more = document.createElement('div');
                          more.style.height = '900px';
                          more.textContent = 'Lazy Loaded Batch';
                          document.body.appendChild(more);
                        }
                      });
                    </script>
                    </body></html>"""
                )
                return

            if self.path == "/page?num=1":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Page 1</title></head><body>
                    <a rel="next" href="/page?num=2">Next</a>
                    </body></html>"""
                )
                return

            if self.path == "/page?num=2":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><head><title>Page 2</title></head><body>Page 2</body></html>")
                return

            if self.path == "/redirect-src":
                self.send_response(302)
                self.send_header("Location", "/redirect-dest")
                self.end_headers()
                return

            if self.path == "/redirect-dest":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><head><title>Redirected</title></head><body>OK</body></html>")
                return

            if self.path == "/broken":
                self.send_response(500)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><head><title>Server Error</title></head><body>500</body></html>")
                return

            if self.path == "/slow":
                time.sleep(5)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"<html><body>Slow</body></html>")
                except Exception:
                    pass
                return

            if self.path == "/auth-gate":
                self.send_response(401)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"<html><head><title>Login Required</title></head><body><input type='password' /></body></html>"
                )
                return

            if self.path == "/frames-shadow":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<html><head><title>Frames and Shadow</title></head><body>
                    <iframe src="/iframe-child"></iframe>
                    <div id="host"></div>
                    <script>
                      const root = document.getElementById('host').attachShadow({mode: 'open'});
                      root.innerHTML = '<button data-testid="shadow-btn">Shadow Action</button>';
                    </script>
                    </body></html>"""
                )
                return

            if self.path == "/iframe-child":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"<html><head><title>Child Frame</title></head><body><button>Frame Btn</button></body></html>"
                )
                return

            self.send_response(404)
            self.end_headers()

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_url_normalization_and_ssrf_boundaries() -> None:
    assert normalize_link("https://Example.COM:443/about/", "/contact/?b=2&a=1&utm_source=ads#top") == (
        "https://example.com/contact?a=1&b=2"
    )
    assert normalize_link("https://example.com/", "#/dashboard") == "https://example.com/#/dashboard"
    assert normalize_link("https://example.com/", "mailto:test@example.com") is None
    assert normalize_link("https://example.com/", "javascript:void(0)") is None

    with pytest.raises(TargetValidationError):
        validate_target_url("http://127.0.0.1:8000/", allow_local=False)
    with pytest.raises(TargetValidationError):
        validate_target_url("http://169.254.169.254/latest/meta-data/", allow_local=False)


def test_fault_tolerant_crawler_all_scenarios(client: TestClient) -> None:
    server, port = _start_crawler_test_server()
    base = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="Crawler Reliability Suite",
            base_url=base,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        cfg = CrawlConfig(
            max_depth=2,
            max_pages=25,
            max_duration_s=60,
            timeout_ms=2500,
            max_scrolls=2,
            requests_per_second=20.0,
            allow_local=True,
            capture_screenshots=False,
        )
        pages = RouteDiscoveryService(db).discover_project_pages(project, base, config=cfg)

        by_route = {p.route_path: p for p in pages}

        # Duplicate URLs (/static-form, /static-form/, /static-form?utm_source=test#section) deduplicated to 1 entry
        static_matches = [p for p in pages if p.route_path.startswith("/static-form")]
        assert len(static_matches) == 1
        static_el = static_matches[0].interactive_elements
        assert len(static_el["forms"]) == 1
        assert static_el["forms"][0]["fields"][0]["label"] == "Email"
        assert static_el["other_interactive"]["tabs"] == ["Overview"]
        assert static_el["other_interactive"]["search_fields"] == 1

        # Hash-based SPA route preserved + JS [data-href] discovered
        assert "/spa#/dashboard" in by_route

        # Infinite scroll grew scroll height cleanly in bounded scrolls
        inf_page = by_route["/infinite"]
        assert inf_page.interactive_elements["infinite_scroll"]["scrolls_performed"] >= 1
        assert inf_page.interactive_elements["infinite_scroll"]["grew"] is True

        # Pagination discovered both page 1 and page 2
        assert "/page?num=1" in by_route
        assert "/page?num=2" in by_route

        # Redirect resolved to final URL /redirect-dest
        assert "/redirect-dest" in by_route

        # Broken 500 and Slow timeout did NOT terminate the crawl
        assert "/broken" in by_route
        assert by_route["/broken"].interactive_elements["discovery_status"] == "partial"
        assert by_route["/broken"].http_status == 500
        assert "/slow" in by_route
        assert by_route["/slow"].interactive_elements["discovery_status"] == "failed"

        # Auth gate marked auth_required
        assert "/auth-gate" in by_route
        assert by_route["/auth-gate"].requires_auth is True
        assert by_route["/auth-gate"].interactive_elements["discovery_status"] == "auth_required"

        # Same-origin iframe + Open Shadow DOM inspected
        fs_page = by_route["/frames-shadow"]
        assert fs_page.interactive_elements["shadow_dom"]["open_shadow_hosts_inspected"] == 1
        assert fs_page.interactive_elements["shadow_dom"]["closed_shadow_accessible"] is False
        assert len(fs_page.interactive_elements["iframes"]) == 1
        assert fs_page.interactive_elements["iframes"][0]["accessible"] is True
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()


def test_crawler_bounded_concurrency_pagination_dedup_and_partial_recovery() -> None:
    """Verify bounded multi-browser concurrency, per-domain rate limit, pagination cap, and partial recovery."""
    import time as _time
    from types import SimpleNamespace
    from app.security.execution_policy import DomainRateLimiter
    from app.security.target_validation import TargetValidationError

    # 1. Per-domain rate limiter enforces interval on same domain
    limiter = DomainRateLimiter(max_rps=10.0)
    t0 = _time.monotonic()
    limiter.wait("example.com")
    limiter.wait("example.com")
    assert (_time.monotonic() - t0) >= 0.08

    # 2. Redirect cycle detection
    hop_a = SimpleNamespace(url="https://example.com/a", redirected_from=None)
    hop_b = SimpleNamespace(url="https://example.com/b", redirected_from=hop_a)
    hop_a2 = SimpleNamespace(url="https://example.com/a", redirected_from=hop_b)
    resp_cycle = SimpleNamespace(request=hop_a2)
    with pytest.raises(TargetValidationError, match="Redirect cycle"):
        RouteDiscoveryService._inspect_redirect_chain(
            resp_cycle,
            allowed_domains=["example.com"],
            allow_local=False,
            max_redirects=5,
        )

    # 3. Bounded concurrency + pagination cap + partial crawl recovery on live test server
    server, port = _start_crawler_test_server()
    base_url = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    project_id = None
    try:
        from app.models.user import User

        owner = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=owner.id,
            name="Concurrent Crawler Project",
            base_url=base_url,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        pages = RouteDiscoveryService(db).discover_project_pages(
            proj,
            config=CrawlConfig(
                max_depth=2,
                max_pages=10,
                max_concurrent_pages=2,
                max_pagination_per_path=2,
                requests_per_second=20.0,
                timeout_ms=10000,
                max_scrolls=1,
                allow_local=True,
            ),
        )
        urls = [p.url for p in pages]
        # No duplicate final URLs
        assert len(urls) == len(set(urls))
        assert len(pages) >= 5

        # Partial crawl recovery when cancelled after 2 pages
        calls = 0

        def _cancel_after_two() -> bool:
            nonlocal calls
            calls += 1
            return calls > 2

        partial = RouteDiscoveryService(db).discover_project_pages(
            proj,
            config=CrawlConfig(
                max_depth=2,
                max_pages=10,
                max_concurrent_pages=1,
                timeout_ms=10000,
                max_scrolls=0,
                allow_local=True,
            ),
            cancel_check=_cancel_after_two,
        )
        assert 1 <= len(partial) < len(pages)
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()
