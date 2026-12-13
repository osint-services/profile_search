"""Route profile URLs to the provider that owns their host."""
from __future__ import annotations

from typing import Any, Iterable
from urllib.parse import urlparse

from .base import InvalidProfileURL, ProfileProvider, ProfileRef, UnsupportedPlatform
from .instagram import InstagramProfileProvider
from .x import XProfileProvider


class ProviderRegistry:
    def __init__(self, providers: Iterable[ProfileProvider], default_platform: str | None = None) -> None:
        self.providers: dict[str, ProfileProvider] = {}
        for provider in providers:
            if provider.platform in self.providers:
                raise ValueError(f"duplicate provider for platform {provider.platform!r}")
            self.providers[provider.platform] = provider
        if default_platform is not None and default_platform not in self.providers:
            raise ValueError(f"default platform {default_platform!r} has no provider")
        self.default_platform = default_platform

    def resolve(self, url: str) -> tuple[ProfileProvider, ProfileRef]:
        """Find the provider for a profile URL and validate the URL with it.

        A value without a host (a bare username) goes to the default platform.
        """
        try:
            host = (urlparse(url.strip()).hostname or "").lower()
        except ValueError as exc:
            raise InvalidProfileURL("Provide a valid profile URL.") from exc
        if not host:
            if self.default_platform is None:
                raise InvalidProfileURL("Provide a full profile URL, including its site.")
            provider = self.providers[self.default_platform]
            return provider, provider.parse_profile_url(url)
        for provider in self.providers.values():
            if host in provider.hosts:
                return provider, provider.parse_profile_url(url)
        supported = ", ".join(provider.display_name for provider in self.providers.values())
        raise UnsupportedPlatform(f"Profiles on {host} are not supported. Supported platforms: {supported}.")

    def lookup(self, url: str) -> dict[str, Any]:
        provider, ref = self.resolve(url)
        return provider.lookup(ref)

    def status(self) -> dict[str, dict[str, Any]]:
        statuses = {}
        for platform, provider in self.providers.items():
            issue = provider.configuration_issue()
            statuses[platform] = {
                "display_name": provider.display_name,
                "configured": issue is None,
                "issue": issue,
                "hosts": sorted(provider.hosts),
            }
        return statuses


def default_registry() -> ProviderRegistry:
    return ProviderRegistry([XProfileProvider(), InstagramProfileProvider()], default_platform="x")
