# Social profile provider contract

`profile_search` looks up public profiles through one provider per platform. `GET /focus?url=...` sends the URL to the provider that owns its host. Every provider returns the same record shape and raises the same errors, so callers such as Whoisit never branch on the platform.

The code lives in [`providers/`](../providers): the contract in `base.py`, routing in `registry.py`, and the adapters in `x.py` and `instagram.py`.

## Provider interface

A provider implements `ProfileProvider`:

| Member | Meaning |
| --- | --- |
| `platform` | Stable lowercase id, such as `x`. Used in records and in readiness status. |
| `display_name` | Name shown to people, such as `X`. |
| `hosts` | Lowercase hostnames whose profile URLs the provider owns, including `www.` and mobile variants. |
| `configuration_issue()` | Returns why the provider cannot run (for example a missing credential), or `None`. Must not make a network call. |
| `parse_profile_url(url)` | Validates the URL and returns a `ProfileRef(platform, username, profile_url)`, with `profile_url` in canonical form. Must not make a network call. Raises `InvalidProfileURL`. |
| `lookup(ref)` | Fetches the profile and returns a record from `build_profile`. Raises a `ProfileLookupError` subclass on any failure. |

To add a platform, implement the interface and register the provider in `default_registry()`. A host may belong to only one provider. A provider whose credentials are missing still registers: it reports the issue in readiness and raises `ProviderNotConfigured` on lookup, so optional platforms never stop the service from starting.

## Routing

- A URL whose host belongs to a provider goes to that provider. Hosts are matched case-insensitively.
- A value with no host, such as a bare username, goes to the default platform (X), which keeps older callers working.
- Any other host is refused with `400` before a provider is called, and the message names the supported platforms.

## Profile record

Every record has these keys, in this order. A provider sets a key to `null` when its platform does not expose that value.

| Key | Type | Meaning |
| --- | --- | --- |
| `platform` | string | The provider's `platform` id. |
| `profile_url` | string | Canonical profile URL. |
| `id` | string | The platform's stable account id. |
| `username` | string | Handle, without `@`. |
| `name` | string or null | Display name. |
| `bio` | string or null | Profile description. |
| `location` | string or null | Free-text location as the account states it. It is not geocoded evidence. |
| `website` | string or null | Link from the profile. |
| `profile_image_url` | string or null | Avatar URL. |
| `profile_banner_url` | string or null | Header image URL. |
| `created_at` | string or null | Account creation time, ISO 8601 with offset. |
| `verified` | boolean or null | The platform's verification flag. |
| `protected` | boolean or null | Whether the account is private or protected. |
| `metrics` | object or null | Public counts as the platform names them, such as `followers_count`. |

Platform-specific values follow the common keys, passed through `build_profile(extra=...)`. They may not replace a common key. X adds `entities`, `most_recent_tweet_id`, `pinned_tweet_id`, `verified_type` and `withheld`. Instagram adds `account_type`; see the [Instagram provider](instagram-provider.md).

## Errors

Error messages are shown to people as is. They explain the corrective action and never include credentials or raw provider responses.

| Error | HTTP status | When |
| --- | --- | --- |
| `InvalidProfileURL` | 400 | The URL does not name a profile on its platform. |
| `UnsupportedPlatform` | 400 | No provider owns the URL's host. |
| `ProviderQuotaExceeded` | 402 | The provider's paid quota or credits are used up. |
| `ProfileNotFound` | 404 | No public profile has that name. |
| `ProviderRateLimited` | 429 | The provider's rate limit was reached. |
| `ProviderAccessRejected` | 502 | The provider rejected the configured credentials or access level. |
| `ProviderUnavailable` | 502 | The provider failed or did not respond. |
| `InvalidProviderResponse` | 502 | The provider answered with data that does not parse. |
| `ProviderNotConfigured` | 503 | The provider's credentials are not set. |

## Readiness

`GET /readyz` returns `200` while at least one provider is configured, with the status of each provider:

```json
{
  "status": "ready",
  "providers": {
    "x": {
      "display_name": "X",
      "configured": true,
      "issue": null,
      "hosts": ["mobile.twitter.com", "mobile.x.com", "twitter.com", "www.twitter.com", "www.x.com", "x.com"]
    }
  }
}
```

`hosts` lets clients tell which profile URLs a provider can inspect before calling `/focus`.

It returns `503` when no provider is configured. Its `detail` lists each provider's issue, and `providers` carries the same status map.
