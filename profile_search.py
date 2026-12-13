"""Compatibility shim for the pre-provider X lookup API.

New code should use ``profile_search.providers``.
"""
from .providers import InvalidProfileURL, InvalidProviderResponse, default_registry
from .providers.x import USER_FIELDS, username_from_url

InvalidXResponse = InvalidProviderResponse
x_username_from_url = username_from_url

__all__ = ["USER_FIELDS", "InvalidProfileURL", "InvalidXResponse", "search_profile", "x_username_from_url"]


def search_profile(arg_url: str) -> dict:
    return default_registry().lookup(arg_url)
