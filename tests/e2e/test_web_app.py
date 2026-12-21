"""The built web app is served at / without shadowing the API or /mcp.

Each test runs its own server with WEB_DIST_DIR pointed at a small stand-in build (or at
nothing), so these tests never need `npm run build`.
"""

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from tests.e2e.conftest import remote, run_server

pytestmark = pytest.mark.skipif(remote(), reason="starts its own local servers")

INDEX = "<!doctype html><html><body><div id='root'>twiggy-web</div></body></html>"
ASSET = "console.log('twiggy');"
ASSET_PATH = "/assets/index-AbC123.js"
LONG_CACHE = "public, max-age=31536000, immutable"
SECRET = "outside-the-build"


@pytest.fixture(scope="module")
def web_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    dist = tmp_path_factory.mktemp("dist")
    (dist / "index.html").write_text(INDEX)
    (dist / "assets").mkdir()
    (dist / "assets" / "index-AbC123.js").write_text(ASSET)
    (dist / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text(SECRET)
    (dist / "leak.txt").symlink_to(outside)
    with run_server(tmp_path_factory, WEB_DIST_DIR=str(dist)) as url:
        yield url


@pytest.mark.parametrize("path", ["/", "/settings", "/chat", "/orders/ord_123", "/login?x=1"])
def test_app_routes_get_index_html_uncached(web_server: str, path: str) -> None:
    r = httpx.get(f"{web_server}{path}")
    assert r.status_code == 200
    assert r.text == INDEX
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-cache"


def test_head_of_an_app_route_answers_like_get(web_server: str) -> None:
    r = httpx.head(f"{web_server}/settings")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"


def test_hashed_assets_are_cached_for_a_year(web_server: str) -> None:
    r = httpx.get(f"{web_server}{ASSET_PATH}")
    assert r.status_code == 200
    assert r.text == ASSET
    assert r.headers["cache-control"] == LONG_CACHE


def test_root_files_are_served_as_themselves(web_server: str) -> None:
    r = httpx.get(f"{web_server}/favicon.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg")


def test_a_symlink_out_of_the_build_is_not_served(web_server: str) -> None:
    r = httpx.get(f"{web_server}/leak.txt")
    assert r.status_code == 404
    assert SECRET not in r.text


@pytest.mark.parametrize("path", ["/assets/missing-123.js", "/robots.txt", "/missing.png"])
def test_missing_files_are_404_not_the_app(web_server: str, path: str) -> None:
    r = httpx.get(f"{web_server}{path}")
    assert r.status_code == 404
    assert INDEX not in r.text


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
@pytest.mark.parametrize("path", ["/api/x", "/api/v1/nothing-here", "/api", "/mcp/extra"])
def test_unknown_api_paths_keep_the_json_404(web_server: str, method: str, path: str) -> None:
    r = httpx.request(method, f"{web_server}{path}")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == {"detail": "Not Found"}


@pytest.mark.parametrize(
    "path",
    [
        "/.well-known/openid-configuration",
        "/.well-known/oauth-protected-resource/other",
        "/.well-known",
        "/oauth/nothing-here",
        "/oauth",
    ],
)
def test_unknown_oauth_and_discovery_paths_are_json_404s(web_server: str, path: str) -> None:
    r = httpx.get(f"{web_server}{path}")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert INDEX not in r.text


def test_wrong_method_on_an_api_route_is_still_405(web_server: str) -> None:
    r = httpx.put(f"{web_server}/api/auth/me")
    assert r.status_code == 405


def test_api_and_mcp_still_answer(web_server: str) -> None:
    assert httpx.get(f"{web_server}/api/health").json() == {"ok": True}
    assert httpx.get(f"{web_server}/api/auth/me").status_code == 401
    r = httpx.post(
        f"{web_server}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert r.status_code == 401  # the MCP endpoint's own answer, not the web app


def test_the_app_starts_without_a_build(tmp_path_factory: pytest.TempPathFactory) -> None:
    missing = tmp_path_factory.mktemp("no-build") / "dist"
    with run_server(tmp_path_factory, WEB_DIST_DIR=str(missing)) as url:
        assert httpx.get(f"{url}/api/health").json() == {"ok": True}
        r = httpx.get(f"{url}/settings")
        assert r.status_code == 404
        assert r.json() == {"detail": "Not Found"}
        assert httpx.get(f"{url}/api/x").status_code == 404


def test_default_dist_is_the_repo_web_build() -> None:
    from twiggy.api.app import default_web_dist

    assert default_web_dist() == Path(__file__).resolve().parents[2] / "web" / "dist"
