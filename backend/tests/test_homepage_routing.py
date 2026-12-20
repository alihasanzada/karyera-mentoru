from fastapi.testclient import TestClient

from app.main import app


def test_bare_domain_and_old_index_open_redesigned_homepage():
    with TestClient(app, follow_redirects=False) as client:
        for path in ("/", "/index.html"):
            for method in ("GET", "HEAD"):
                response = client.request(method, path)
                assert response.status_code == 308
                assert response.headers["location"] == "/dizayn/"

        page = client.get("/dizayn/")
        assert page.status_code == 200
        assert 'id="hero-title"' in page.text
        assert client.get("/dizayn/js/script.js").status_code == 200
        assert client.get("/js/app.js").status_code == 404
        assert client.get("/health").json() == {"status": "ok"}
