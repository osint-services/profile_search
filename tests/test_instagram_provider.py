import hashlib
import hmac
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from profile_search.providers import COMMON_PROFILE_FIELDS, InvalidProfileURL, InstagramProfileProvider
from profile_search.server import app

FIXTURES = Path(__file__).parent / "fixtures" / "instagram"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(name="instagram_configured")
def configure_instagram(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "fixture-instagram-token")
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "17841400000000000")
    monkeypatch.delenv("INSTAGRAM_GRAPH_API_VERSION", raising=False)
    monkeypatch.delenv("INSTAGRAM_APP_SECRET", raising=False)


def mock_graph(monkeypatch, handler):
    transport = httpx.MockTransport(handler)

    def request(url, **kwargs):
        with httpx.Client(transport=transport, timeout=kwargs.pop("timeout")) as client:
            return client.get(url, **kwargs)

    monkeypatch.setattr(httpx, "get", request)


def no_network(monkeypatch):
    def unexpected_call(*args, **kwargs):
        pytest.fail("the request reached the Instagram Graph API")

    monkeypatch.setattr(httpx, "get", unexpected_call)


@pytest.mark.parametrize("url,username", [
    ("https://www.instagram.com/fixture.studio/", "fixture.studio"),
    ("https://instagram.com/fixture_studio", "fixture_studio"),
    ("https://m.instagram.com/Fixture.Studio/?hl=en", "Fixture.Studio"),
    ("https://www.instagram.com/@fixture/", "fixture"),
])
def test_profile_urls_are_parsed(url, username):
    ref = InstagramProfileProvider().parse_profile_url(url)
    assert ref.username == username
    assert ref.profile_url == f"https://www.instagram.com/{username}/"


@pytest.mark.parametrize("url", [
    "https://www.instagram.com/",
    "https://www.instagram.com/p/C0DE123/",
    "https://www.instagram.com/explore/tags/osint/",
    "https://www.instagram.com/.leading/",
    "https://www.instagram.com/trailing./",
    "https://www.instagram.com/two..periods/",
    "https://www.instagram.com/has-hyphen/",
    "https://www.instagram.com/" + "a" * 31,
    "https://www.instagram.com/name){id}/",
])
def test_invalid_profile_urls_are_rejected(url):
    with pytest.raises(InvalidProfileURL):
        InstagramProfileProvider().parse_profile_url(url)


@pytest.mark.usefixtures("instagram_configured")
def test_business_discovery_returns_a_normalized_profile(monkeypatch):
    def graph(request):
        assert request.url.host == "graph.facebook.com"
        assert request.url.path == "/v23.0/17841400000000000"
        assert request.url.params["access_token"] == "fixture-instagram-token"
        assert "appsecret_proof" not in request.url.params
        fields = request.url.params["fields"]
        assert fields.startswith("business_discovery.username(fixture.studio){")
        assert {"biography", "followers_count", "media_count"} <= set(fields[fields.index("{") + 1:-1].split(","))
        return httpx.Response(200, json=fixture("business_discovery.json"))

    mock_graph(monkeypatch, graph)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 200
    profile = response.json()
    assert tuple(profile)[: len(COMMON_PROFILE_FIELDS)] == COMMON_PROFILE_FIELDS
    assert profile["platform"] == "instagram"
    assert profile["profile_url"] == "https://www.instagram.com/fixture.studio/"
    assert profile["id"] == "17841400000000001"
    assert profile["name"] == "Fixture Studio"
    assert profile["bio"] == "Synthetic business account used in tests."
    assert profile["website"] == "https://example.com/"
    assert profile["profile_image_url"] == "https://example.com/avatar.jpg"
    assert profile["metrics"] == {"followers_count": 1520, "follows_count": 87, "media_count": 42}
    assert profile["verified"] is None
    assert profile["created_at"] is None
    assert profile["account_type"] == "professional"


@pytest.mark.usefixtures("instagram_configured")
def test_graph_api_version_can_be_configured(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_GRAPH_API_VERSION", "v24.0")

    def graph(request):
        assert request.url.path == "/v24.0/17841400000000000"
        return httpx.Response(200, json=fixture("business_discovery.json"))

    mock_graph(monkeypatch, graph)
    with TestClient(app) as client:
        assert client.get("/focus", params={"url": "https://instagram.com/fixture.studio"}).status_code == 200


@pytest.mark.usefixtures("instagram_configured")
def test_appsecret_proof_is_sent_when_the_app_secret_is_set(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "fixture-app-secret")
    expected = hmac.new(b"fixture-app-secret", b"fixture-instagram-token", hashlib.sha256).hexdigest()

    def graph(request):
        assert request.url.params["appsecret_proof"] == expected
        assert "fixture-app-secret" not in str(request.url)
        return httpx.Response(200, json=fixture("business_discovery.json"))

    mock_graph(monkeypatch, graph)
    with TestClient(app) as client:
        assert client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"}).status_code == 200


@pytest.mark.parametrize("secret,message,summary", [
    (None, "API calls from the server require an appsecret_proof argument", "Set INSTAGRAM_APP_SECRET"),
    ("fixture-app-secret", "Invalid appsecret_proof provided in the API argument", "Check that INSTAGRAM_APP_SECRET"),
])
@pytest.mark.usefixtures("instagram_configured")
def test_appsecret_proof_errors_are_actionable(monkeypatch, secret, message, summary):
    if secret:
        monkeypatch.setenv("INSTAGRAM_APP_SECRET", secret)
    error = {"error": {"message": message, "type": "GraphMethodException", "code": 100, "fbtrace_id": "FIXTURE"}}
    mock_graph(monkeypatch, lambda request: httpx.Response(400, json=error))
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert summary in detail
    assert "fixture-app-secret" not in detail


@pytest.mark.parametrize("http_status,name,expected,summary", [
    (400, "error_not_professional.json", 404, "Only business and creator accounts"),
    (400, "error_rate_limited.json", 429, "rate limit"),
    (400, "error_token_expired.json", 502, "INSTAGRAM_ACCESS_TOKEN"),
    (403, "error_permission.json", 502, "permission for business discovery"),
])
@pytest.mark.usefixtures("instagram_configured")
def test_graph_errors_are_actionable(monkeypatch, http_status, name, expected, summary):
    mock_graph(monkeypatch, lambda request: httpx.Response(http_status, json=fixture(name)))
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == expected
    detail = response.json()["detail"]
    assert summary in detail
    assert "fixture-instagram-token" not in detail
    assert "OAuthException" not in detail


@pytest.mark.usefixtures("instagram_configured")
def test_unexpected_graph_failures_are_bad_gateway(monkeypatch):
    mock_graph(monkeypatch, lambda request: httpx.Response(500, text="raw upstream failure"))
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 502
    assert "raw upstream" not in response.json()["detail"]


@pytest.mark.usefixtures("instagram_configured")
def test_graph_timeouts_are_bad_gateway(monkeypatch):
    def graph(request):
        raise httpx.ReadTimeout("raw upstream timing detail", request=request)

    mock_graph(monkeypatch, graph)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 502
    assert "raw upstream" not in response.json()["detail"]


@pytest.mark.usefixtures("instagram_configured")
def test_malformed_discovery_data_is_bad_gateway(monkeypatch):
    mock_graph(monkeypatch, lambda request: httpx.Response(200, json={"business_discovery": {"name": "No id"}}))
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 502
    assert response.json()["detail"] == "Instagram returned invalid profile data."


def test_lookups_without_credentials_are_unavailable(monkeypatch):
    monkeypatch.delenv("INSTAGRAM_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "17841400000000000")
    no_network(monkeypatch)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 503
    assert "INSTAGRAM_ACCESS_TOKEN is missing" in response.json()["detail"]


def test_non_numeric_account_id_is_rejected_before_a_request(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "fixture-instagram-token")
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "../me")
    no_network(monkeypatch)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://www.instagram.com/fixture.studio/"})
    assert response.status_code == 503
    assert "numeric id" in response.json()["detail"]


def test_x_keeps_working_without_instagram(monkeypatch):
    monkeypatch.setenv("TWEEPY_BEARER_TOKEN", "fixture-token")
    monkeypatch.delenv("INSTAGRAM_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", raising=False)

    def provider(request):
        assert request.url.host == "api.x.com"
        return httpx.Response(200, json={"data": {"id": "1", "name": "Example", "username": "example"}})

    mock_graph(monkeypatch, provider)
    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 200
        response = client.get("/focus", params={"url": "https://x.com/example"})
    assert response.status_code == 200
    assert response.json()["platform"] == "x"


@pytest.mark.usefixtures("instagram_configured")
def test_instagram_alone_makes_the_service_ready(monkeypatch):
    monkeypatch.delenv("TWEEPY_BEARER_TOKEN", raising=False)
    monkeypatch.delenv("BEARER_TOKEN", raising=False)
    with TestClient(app) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    providers = response.json()["providers"]
    assert providers["instagram"]["configured"] is True
    assert providers["x"]["configured"] is False
