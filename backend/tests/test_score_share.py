from test_api import api, evaluation, signup
from app.services import history


def test_share_link_only_exposes_score_and_can_be_revoked(api, evaluation):
    client, factory = api
    first = signup(client, "share-owner@example.com")
    other = signup(client, "share-other@example.com")
    with factory() as db:
        record = history.save_record(db, "user-1", "evaluation", "private.pdf", evaluation, score=78)
    assert client.post(f"/api/score-share/{record}", cookies=other).status_code == 404
    created = client.post(f"/api/score-share/{record}", cookies=first)
    assert created.status_code == 201
    path = "/api/score-share/" + created.json()["token"]
    assert client.get(path).json() == {"score": 78}
    assert client.get(path).headers["cache-control"] == "no-store"
    assert client.delete(f"/api/score-share/{record}", cookies=other).status_code == 404
    assert client.delete(f"/api/score-share/{record}", cookies=first).status_code == 200
    assert client.get(path).status_code == 404
    created = client.post(f"/api/score-share/{record}", cookies=first)
    path = "/api/score-share/" + created.json()["token"]
    assert client.delete(f"/api/history/{record}", cookies=first).status_code == 200
    assert client.get(path).status_code == 404
