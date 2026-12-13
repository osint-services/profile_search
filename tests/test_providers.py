import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from profile_search.providers import (
    COMMON_PROFILE_FIELDS,
    InvalidProfileURL,
    ProfileNotFound,
    ProfileProvider,
    ProfileRef,
    ProviderRegistry,
    UnsupportedPlatform,
    XProfileProvider,
    build_profile,
    default_registry,
)
from profile_search.server import app


class FakeProvider:
    platform = "example"
    display_name = "Example"
    hosts = frozenset({"example.social"})

    def __init__(self, issue=None):
        self.issue = issue

    def configuration_issue(self):
        return self.issue

    def parse_profile_url(self, url):
        username = url.rstrip("/").rsplit("/", 1)[-1]
        if not username or username == "example.social":
            raise InvalidProfileURL("Provide a URL with an Example username.")
        return ProfileRef(self.platform, username, f"https://example.social/{username}")

    def lookup(self, ref):
        if ref.username == "missing":
            raise ProfileNotFound("Example could not find that public profile.")
        return build_profile(ref=ref, id="1", username=ref.username, name="Fixture", extra={"karma": 7})


def test_providers_satisfy_the_contract():
    assert isinstance(XProfileProvider(), ProfileProvider)
    assert isinstance(FakeProvider(), ProfileProvider)


def test_profile_records_always_carry_common_fields():
    ref = ProfileRef("example", "someone", "https://example.social/someone")
    record = build_profile(ref=ref, id="1", username="someone", name=None, extra={"karma": 7})
    assert tuple(record)[: len(COMMON_PROFILE_FIELDS)] == COMMON_PROFILE_FIELDS
    assert record["platform"] == "example"
    assert record["profile_url"] == "https://example.social/someone"
    assert record["bio"] is None
    assert record["karma"] == 7


def test_platform_fields_cannot_replace_common_fields():
    ref = ProfileRef("example", "someone", "https://example.social/someone")
    with pytest.raises(ValueError):
        build_profile(ref=ref, id="1", username="someone", name=None, extra={"bio": "spoofed"})


@pytest.mark.parametrize("url", [
    "https://x.com/example",
    "https://twitter.com/example/status/1",
    "https://www.twitter.com/example",
    "https://MOBILE.X.COM/example",
    "example",
])
def test_registry_routes_x_hosts_and_bare_usernames_to_x(url):
    provider, ref = default_registry().resolve(url)
    assert provider.platform == "x"
    assert ref.username == "example"
    assert ref.profile_url == "https://x.com/example"


def test_registry_rejects_hosts_without_a_provider():
    with pytest.raises(UnsupportedPlatform, match="github.com are not supported. Supported platforms: X, Instagram."):
        default_registry().resolve("https://github.com/example")


def test_registry_routes_to_each_platform():
    registry = ProviderRegistry([XProfileProvider(), FakeProvider()], default_platform="x")
    assert registry.lookup("https://example.social/someone")["karma"] == 7
    assert registry.resolve("https://x.com/someone")[0].platform == "x"
    with pytest.raises(ProfileNotFound):
        registry.lookup("https://example.social/missing")


def test_registry_rejects_duplicate_platforms():
    with pytest.raises(ValueError):
        ProviderRegistry([FakeProvider(), FakeProvider()])


def test_registry_without_default_requires_a_host():
    with pytest.raises(InvalidProfileURL):
        ProviderRegistry([FakeProvider()]).resolve("someone")


def test_registry_reports_each_provider_status():
    registry = ProviderRegistry([FakeProvider(issue="EXAMPLE_TOKEN is missing.")])
    assert registry.status() == {
        "example": {
            "display_name": "Example",
            "configured": False,
            "issue": "EXAMPLE_TOKEN is missing.",
            "hosts": ["example.social"],
        },
    }


def test_unsupported_platform_is_a_bad_request(monkeypatch):
    monkeypatch.setenv("TWEEPY_BEARER_TOKEN", "fixture-token")

    def unexpected_call(*args, **kwargs):
        pytest.fail("an unsupported platform reached the X provider")

    monkeypatch.setattr(httpx, "get", unexpected_call)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://github.com/example"})
    assert response.status_code == 400
    assert "not supported" in response.json()["detail"]


def test_x_lookup_returns_platform_and_canonical_url(monkeypatch):
    monkeypatch.setenv("TWEEPY_BEARER_TOKEN", "fixture-token")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": {
        "id": "123", "name": "Example", "username": "Example",
    }}))

    def request(url, **kwargs):
        with httpx.Client(transport=transport, timeout=kwargs.pop("timeout")) as client:
            return client.get(url, **kwargs)

    monkeypatch.setattr(httpx, "get", request)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://twitter.com/Example"})
    assert response.status_code == 200
    profile = response.json()
    assert profile["platform"] == "x"
    assert profile["profile_url"] == "https://x.com/Example"
    assert set(COMMON_PROFILE_FIELDS) <= set(profile)


def test_x_unknown_user_in_a_200_response_is_not_found(monkeypatch):
    monkeypatch.setenv("TWEEPY_BEARER_TOKEN", "fixture-token")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "errors": [{"title": "Not Found Error", "detail": "Could not find user with username: [nobody]."}],
    }))

    def request(url, **kwargs):
        with httpx.Client(transport=transport, timeout=kwargs.pop("timeout")) as client:
            return client.get(url, **kwargs)

    monkeypatch.setattr(httpx, "get", request)
    with TestClient(app) as client:
        response = client.get("/focus", params={"url": "https://x.com/nobody"})
    assert response.status_code == 404
    assert "could not find" in response.json()["detail"]


def test_readiness_reports_provider_status(monkeypatch):
    monkeypatch.setenv("TWEEPY_BEARER_TOKEN", "fixture-token")
    monkeypatch.delenv("INSTAGRAM_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", raising=False)
    with TestClient(app) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "providers": {
            "x": {
                "display_name": "X",
                "configured": True,
                "issue": None,
                "hosts": sorted(XProfileProvider.hosts),
            },
            "instagram": {
                "display_name": "Instagram",
                "configured": False,
                "issue": "INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_BUSINESS_ACCOUNT_ID are missing.",
                "hosts": ["instagram.com", "m.instagram.com", "www.instagram.com"],
            },
        },
    }


def test_readiness_fails_when_no_provider_is_configured(monkeypatch):
    for name in ("TWEEPY_BEARER_TOKEN", "BEARER_TOKEN", "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_BUSINESS_ACCOUNT_ID"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Profile inspection is not configured: TWEEPY_BEARER_TOKEN is missing. "
        "INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_BUSINESS_ACCOUNT_ID are missing."
    )
    assert response.json()["providers"]["x"]["configured"] is False
    assert response.json()["providers"]["x"]["issue"] == "TWEEPY_BEARER_TOKEN is missing."
