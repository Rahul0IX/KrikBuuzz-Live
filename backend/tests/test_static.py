"""The built client is served by the API process, with a page fallback that never hides API errors."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.static import find_client_dir, mount_client


@pytest.fixture
def client(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Krikbuzz</title>")
    (tmp_path / "assets" / "app-abc123.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("outside the client folder")
    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    mount_client(app, tmp_path)
    return TestClient(app)


def test_root_and_deep_links_return_the_page(client):
    for path in ("/", "/match/demo", "/some/deep/link"):
        r = client.get(path)
        assert r.status_code == 200 and "Krikbuzz" in r.text, path
        assert r.headers["cache-control"] == "no-cache"


def test_head_requests_to_the_page_are_answered(client):
    assert client.head("/").status_code == 200


def test_real_files_are_served_and_hashed_assets_are_cached(client):
    r = client.get("/assets/app-abc123.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    assert client.get("/favicon.svg").status_code == 200


def test_missing_asset_is_a_404_not_the_page(client):
    assert client.get("/assets/missing.js").status_code == 404


def test_api_routes_win_and_unknown_api_paths_stay_404(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    r = client.get("/api/nope")
    assert r.status_code == 404 and "Krikbuzz" not in r.text
    assert client.get("/ws").status_code == 404


def test_cannot_read_files_outside_the_client_folder(client):
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
        r = client.get(path)
        assert "outside the client folder" not in r.text, path


def test_find_client_dir(tmp_path):
    assert find_client_dir(str(tmp_path)) is None
    (tmp_path / "index.html").write_text("x")
    assert find_client_dir(str(tmp_path)) == tmp_path


def test_the_service_worker_is_served_from_the_root_and_never_cached(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.static import mount_client
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "sw.js").write_text("self.addEventListener('push', () => {});")
    app = FastAPI()
    mount_client(app, tmp_path)
    r = TestClient(app).get("/sw.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and "push" in r.text
    assert "javascript" in r.headers["content-type"]
