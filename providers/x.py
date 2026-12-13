"""X (formerly Twitter) profile provider, using the X API v2 user lookup."""
from __future__ import annotations

import os
import re
from datetime import datetime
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
    ProviderQuotaExceeded,
    ProviderRateLimited,
    ProviderUnavailable,
    build_profile,
)

USER_FIELDS = ",".join((
    "created_at",
    "description",
    "entities",
    "location",
    "most_recent_tweet_id",
    "pinned_tweet_id",
    "profile_banner_url",
    "profile_image_url",
    "protected",
    "public_metrics",
    "url",
    "verified",
    "verified_type",
    "withheld",
))

USERNAME_PATTERN = re.compile(r"[A-Za-z0-9_]{1,15}")
LOOKUP_FAILED = "X profile lookup failed. Check the provider status and try again."


def bearer_token() -> str | None:
    return os.getenv("TWEEPY_BEARER_TOKEN") or os.getenv("BEARER_TOKEN")


def username_from_url(url: str) -> str:
    try:
        username = urlparse(url).path.strip("/").split("/")[0]
    except ValueError as exc:
        raise InvalidProfileURL("Provide a URL with a valid X username.") from exc
    if not USERNAME_PATTERN.fullmatch(username):
        raise InvalidProfileURL("Provide a URL with a valid X username.")
    return username


def error_for_status(response: httpx.Response) -> Exception:
    provider_status = response.status_code
    if provider_status == 402 or "credits depleted" in response.text.lower():
        return ProviderQuotaExceeded(
            "X API credits are depleted. Add credits or update the X developer project before inspecting profiles."
        )
    if provider_status == 429:
        return ProviderRateLimited(
            "The X API rate limit has been reached. Wait for the limit to reset and try again."
        )
    if provider_status in {401, 403}:
        return ProviderAccessRejected(
            "X rejected the configured bearer token or its project access. "
            "Check the X integration credentials and access level."
        )
    if provider_status == 404:
        return ProfileNotFound("X could not find that public profile.")
    return ProviderUnavailable(LOOKUP_FAILED)


def iso_timestamp(value: str | None) -> str | None:
    if value is None:
        return None
    return str(datetime.fromisoformat(value.replace("Z", "+00:00")))


class XProfileProvider:
    platform = "x"
    display_name = "X"
    hosts = frozenset({
        "x.com", "www.x.com", "mobile.x.com",
        "twitter.com", "www.twitter.com", "mobile.twitter.com",
    })

    def __init__(self, timeout: float = 15) -> None:
        self.timeout = timeout

    def configuration_issue(self) -> str | None:
        return None if bearer_token() else "TWEEPY_BEARER_TOKEN is missing."

    def parse_profile_url(self, url: str) -> ProfileRef:
        username = username_from_url(url)
        return ProfileRef(platform=self.platform, username=username, profile_url=f"https://x.com/{username}")

    def lookup(self, ref: ProfileRef) -> dict[str, Any]:
        token = bearer_token()
        if not token:
            raise ProviderNotConfigured(
                "Missing TWEEPY_BEARER_TOKEN environment variable. "
                "Set TWEEPY_BEARER_TOKEN before running the app."
            )
        try:
            response = httpx.get(
                f"https://api.x.com/2/users/by/username/{ref.username}",
                headers={"Authorization": f"Bearer {token}"},
                params={"user.fields": USER_FIELDS},
                timeout=self.timeout,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise error_for_status(exc.response) from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable(LOOKUP_FAILED) from exc

        try:
            user = response.json().get("data")
            if user is None:
                # X answers 200 with an "errors" list when no user has that name.
                raise ProfileNotFound("X could not find that public profile.")
            return build_profile(
                ref=ref,
                id=str(user["id"]),
                username=user["username"],
                name=user["name"],
                bio=user.get("description"),
                location=user.get("location"),
                website=user.get("url"),
                profile_image_url=user.get("profile_image_url"),
                profile_banner_url=user.get("profile_banner_url"),
                created_at=iso_timestamp(user.get("created_at")),
                verified=user.get("verified"),
                protected=user.get("protected"),
                metrics=user.get("public_metrics"),
                extra={
                    "entities": user.get("entities"),
                    "most_recent_tweet_id": user.get("most_recent_tweet_id"),
                    "pinned_tweet_id": user.get("pinned_tweet_id"),
                    "verified_type": user.get("verified_type"),
                    "withheld": user.get("withheld"),
                },
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise InvalidProviderResponse("X returned invalid profile data.") from exc
