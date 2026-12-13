"""The social profile provider contract.

Every platform adapter (X today; Instagram and others later) implements
``ProfileProvider``. The service routes a profile URL to the provider that owns
its host, and every provider returns the same normalized record and raises the
same typed errors, so callers never branch on the platform.

See docs/provider-contract.md for the full contract.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

# Keys present in every profile record, whatever the platform. A provider sets
# a key to None when its platform does not expose that value.
COMMON_PROFILE_FIELDS = (
    "platform",
    "profile_url",
    "id",
    "username",
    "name",
    "bio",
    "location",
    "website",
    "profile_image_url",
    "profile_banner_url",
    "created_at",
    "verified",
    "protected",
    "metrics",
)


class ProfileLookupError(Exception):
    """Base class for lookup failures.

    The message is shown to users as is, so it must explain the corrective
    action without exposing credentials or raw provider responses.
    """

    http_status = 502


class InvalidProfileURL(ProfileLookupError, ValueError):
    http_status = 400


class UnsupportedPlatform(InvalidProfileURL):
    http_status = 400


class ProviderNotConfigured(ProfileLookupError, RuntimeError):
    http_status = 503


class ProfileNotFound(ProfileLookupError):
    http_status = 404


class ProviderQuotaExceeded(ProfileLookupError):
    http_status = 402


class ProviderRateLimited(ProfileLookupError):
    http_status = 429


class ProviderAccessRejected(ProfileLookupError):
    http_status = 502


class ProviderUnavailable(ProfileLookupError):
    http_status = 502


class InvalidProviderResponse(ProviderUnavailable):
    http_status = 502


@dataclass(frozen=True)
class ProfileRef:
    """A validated pointer to one profile on one platform."""

    platform: str
    username: str
    profile_url: str


@runtime_checkable
class ProfileProvider(Protocol):
    platform: str
    """Stable lowercase id used in records and status maps, e.g. ``"x"``."""

    display_name: str
    """Human-readable platform name, e.g. ``"X"``."""

    hosts: frozenset[str]
    """Lowercase hostnames whose profile URLs this provider owns."""

    def configuration_issue(self) -> str | None:
        """Return why the provider cannot run, or None when it is configured."""

    def parse_profile_url(self, url: str) -> ProfileRef:
        """Validate a profile URL without any network call.

        Raises InvalidProfileURL when the URL does not name a profile.
        """

    def lookup(self, ref: ProfileRef) -> dict[str, Any]:
        """Fetch one profile and return it as a record from build_profile.

        Raises a ProfileLookupError subclass on any failure.
        """


def build_profile(
    *,
    ref: ProfileRef,
    id: str,  # pylint: disable=redefined-builtin
    username: str,
    name: str | None,
    bio: str | None = None,
    location: str | None = None,
    website: str | None = None,
    profile_image_url: str | None = None,
    profile_banner_url: str | None = None,
    created_at: str | None = None,
    verified: bool | None = None,
    protected: bool | None = None,
    metrics: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a normalized profile record.

    ``extra`` carries platform-specific fields. They sit beside the common
    fields and may not replace one.
    """
    record: dict[str, Any] = {
        "platform": ref.platform,
        "profile_url": ref.profile_url,
        "id": id,
        "username": username,
        "name": name,
        "bio": bio,
        "location": location,
        "website": website,
        "profile_image_url": profile_image_url,
        "profile_banner_url": profile_banner_url,
        "created_at": created_at,
        "verified": verified,
        "protected": protected,
        "metrics": metrics,
    }
    for key, value in (extra or {}).items():
        if key in record:
            raise ValueError(f"platform field {key!r} would replace a common profile field")
        record[key] = value
    return record
