"""Instagram profile provider, using Instagram Graph API business discovery.

Business discovery lets an app read public metadata about another Instagram
professional (business or creator) account, by username, through the app's
own professional account. Personal accounts cannot be looked up this way.

The request shape, error codes and fields follow Meta's documentation. They are
still to be confirmed against authorized test accounts in
osint-services/profile_search#5; see docs/instagram-provider.md.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from .base import (
    InvalidProfileURL,
    InvalidProviderResponse,
    ProfileNotFound,
    ProfileRef,
    ProviderAccessRejected,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
    build_profile,
)

DEFAULT_GRAPH_API_VERSION = "v23.0"
DISCOVERY_FIELDS = ",".join((
    "id",
    "username",
    "name",
    "biography",
    "website",
    "profile_picture_url",
    "followers_count",
    "follows_count",
    "media_count",
))

# 1 to 30 letters, digits, periods and underscores, with no period at either
# end and no two periods in a row.
USERNAME_PATTERN = re.compile(r"(?!.*\.\.)(?!\.)[A-Za-z0-9._]{1,30}(?<!\.)")
GRAPH_VERSION_PATTERN = re.compile(r"v\d+\.\d+")
# First path segments that are Instagram pages, not profiles.
RESERVED_PATHS = frozenset({
    "about", "accounts", "developer", "direct", "explore", "legal", "p",
    "reel", "reels", "stories", "tv", "web",
})
INVALID_URL = "Provide a URL with a valid Instagram username."
LOOKUP_FAILED = "Instagram profile lookup failed. Check the provider status and try again."
NOT_FOUND = (
    "Instagram could not find a public professional account with that username. "
    "Only business and creator accounts can be looked up."
)

# Graph API error codes (https://developers.facebook.com/docs/graph-api/guides/error-handling).
RATE_LIMIT_CODES = frozenset({4, 17, 32, 613})
TOKEN_CODES = frozenset({102, 190})
PERMISSION_CODES = frozenset({3, 10}) | frozenset(range(200, 300))
NOT_FOUND_CODES = frozenset({110})
NOT_FOUND_SUBCODES = frozenset({2207013})
# Meta reports a missing or wrong appsecret_proof as a generic code 100
# (invalid parameter) error, so it is recognised by its message.
APPSECRET_PROOF_CODE = 100


def access_token() -> str | None:
    return os.getenv("INSTAGRAM_ACCESS_TOKEN") or None


def business_account_id() -> str | None:
    return os.getenv("INSTAGRAM_BUSINESS_ACCOUNT_ID") or None


def app_secret() -> str | None:
    return os.getenv("INSTAGRAM_APP_SECRET") or None


def appsecret_proof(token: str, secret: str) -> str:
    """The HMAC-SHA256 of the access token, keyed with the app secret, as Meta specifies."""
    return hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()


def graph_api_version() -> str:
    version = os.getenv("INSTAGRAM_GRAPH_API_VERSION") or DEFAULT_GRAPH_API_VERSION
    return version if GRAPH_VERSION_PATTERN.fullmatch(version) else DEFAULT_GRAPH_API_VERSION


def username_from_url(url: str) -> str:
    try:
        segments = [segment for segment in urlparse(url).path.split("/") if segment]
    except ValueError as exc:
        raise InvalidProfileURL(INVALID_URL) from exc
    username = segments[0].lstrip("@") if segments else ""
    if username.lower() in RESERVED_PATHS or not USERNAME_PATTERN.fullmatch(username):
        raise InvalidProfileURL(INVALID_URL)
    return username


def graph_error(response: httpx.Response) -> dict[str, Any]:
    try:
        error = response.json().get("error")
    except (AttributeError, ValueError):
        return {}
    return error if isinstance(error, dict) else {}


def error_for_response(response: httpx.Response) -> Exception:
    error = graph_error(response)
    code = error.get("code")
    subcode = error.get("error_subcode")
    if response.status_code == 429 or code in RATE_LIMIT_CODES:
        return ProviderRateLimited(
            "The Instagram Graph API rate limit has been reached. Wait for the limit to reset and try again."
        )
    if code == APPSECRET_PROOF_CODE and "appsecret_proof" in str(error.get("message", "")).lower():
        if app_secret():
            return ProviderAccessRejected(
                "Instagram rejected the appsecret_proof. Check that INSTAGRAM_APP_SECRET is the secret "
                "of the Meta app that issued INSTAGRAM_ACCESS_TOKEN."
            )
        return ProviderAccessRejected(
            "The Meta app requires appsecret_proof. Set INSTAGRAM_APP_SECRET to the app's secret."
        )
    if code in NOT_FOUND_CODES or subcode in NOT_FOUND_SUBCODES:
        return ProfileNotFound(NOT_FOUND)
    if response.status_code == 401 or code in TOKEN_CODES:
        return ProviderAccessRejected(
            "Instagram rejected the configured access token. It may have expired; "
            "generate a new token for the Instagram professional account and update INSTAGRAM_ACCESS_TOKEN."
        )
    if response.status_code == 403 or code in PERMISSION_CODES:
        return ProviderAccessRejected(
            "The Instagram app does not have permission for business discovery. "
            "Check the Meta app's permissions and the account set in INSTAGRAM_BUSINESS_ACCOUNT_ID."
        )
    if response.status_code == 404:
        return ProfileNotFound(NOT_FOUND)
    return ProviderUnavailable(LOOKUP_FAILED)


def count_metrics(profile: dict[str, Any]) -> dict[str, int] | None:
    metrics = {
        key: profile[key]
        for key in ("followers_count", "follows_count", "media_count")
        if isinstance(profile.get(key), int) and not isinstance(profile.get(key), bool)
    }
    return metrics or None


class InstagramProfileProvider:
    platform = "instagram"
    display_name = "Instagram"
    hosts = frozenset({"instagram.com", "www.instagram.com", "m.instagram.com"})

    def __init__(self, timeout: float = 15) -> None:
        self.timeout = timeout

    def configuration_issue(self) -> str | None:
        missing = [
            name
            for name, value in (
                ("INSTAGRAM_ACCESS_TOKEN", access_token()),
                ("INSTAGRAM_BUSINESS_ACCOUNT_ID", business_account_id()),
            )
            if not value
        ]
        if not missing:
            return None
        return f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} missing."

    def parse_profile_url(self, url: str) -> ProfileRef:
        username = username_from_url(url)
        return ProfileRef(
            platform=self.platform,
            username=username,
            profile_url=f"https://www.instagram.com/{username}/",
        )

    def lookup(self, ref: ProfileRef) -> dict[str, Any]:
        issue = self.configuration_issue()
        if issue:
            raise ProviderNotConfigured(
                f"Instagram profile lookups are not configured: {issue} "
                "Set them before inspecting Instagram profiles."
            )
        account_id = business_account_id()
        if not str(account_id).isdigit():
            raise ProviderNotConfigured(
                "INSTAGRAM_BUSINESS_ACCOUNT_ID must be the numeric id of the app's Instagram professional account."
            )
        token = access_token()
        params = {
            # The username is validated by USERNAME_PATTERN, so it cannot
            # change the field expression.
            "fields": f"business_discovery.username({ref.username}){{{DISCOVERY_FIELDS}}}",
            "access_token": token,
        }
        secret = app_secret()
        if secret:
            params["appsecret_proof"] = appsecret_proof(token, secret)
        try:
            response = httpx.get(
                f"https://graph.facebook.com/{graph_api_version()}/{account_id}",
                params=params,
                timeout=self.timeout,
            )
        except httpx.RequestError as exc:
            raise ProviderUnavailable(LOOKUP_FAILED) from exc
        if response.is_error:
            raise error_for_response(response)

        try:
            profile = response.json().get("business_discovery")
            if not profile:
                raise ProfileNotFound(NOT_FOUND)
            username = profile["username"]
            return build_profile(
                ref=ProfileRef(
                    platform=self.platform,
                    username=username,
                    profile_url=f"https://www.instagram.com/{username}/",
                ),
                id=str(profile["id"]),
                username=username,
                name=profile.get("name"),
                bio=profile.get("biography"),
                website=profile.get("website"),
                profile_image_url=profile.get("profile_picture_url"),
                metrics=count_metrics(profile),
                extra={"account_type": "professional"},
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidProviderResponse("Instagram returned invalid profile data.") from exc
