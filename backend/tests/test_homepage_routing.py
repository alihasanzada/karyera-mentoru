import re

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


def test_redesigned_homepage_revalidates_and_loads_the_consent_aware_script():
    with TestClient(app) as client:
        for path in ("/dizayn/", "/dizayn/index.html"):
            page = client.get(path)
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-cache"
            assert client.get(path, headers={"If-None-Match": page.headers["etag"]}).status_code == 304
            script = re.search(r'src="(js/script\.js\?v=[\w-]+)"', page.text)
            assert script is not None
            asset = client.get("/dizayn/" + script.group(1))
            assert asset.status_code == 200
            assert 'form.append("consent", "true")' in asset.text
            assert 'querySelector("#cv-consent").checked' in asset.text
