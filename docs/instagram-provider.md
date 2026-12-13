# Instagram provider

The Instagram provider looks up public Instagram profiles through [business discovery](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/business-discovery) in the Instagram Graph API. It follows the [social profile provider contract](provider-contract.md) and is optional: without credentials the service starts normally, reports Instagram as not configured in `/readyz`, and answers Instagram lookups with `503`.

> **Not yet validated.** The request, fields and error mapping follow Meta's documentation and are tested against synthetic fixtures. Confirm them with authorized test accounts in osint-services/profile_search#5, then replace the fixtures in `tests/fixtures/instagram/` with sanitized captures.

## What it can look up

Business discovery reads public metadata about Instagram **professional accounts** (business and creator accounts), by username, through the app's own professional account. It cannot look up personal accounts; those return `404` with a message that says so.

Use it only for accounts and purposes allowed by Meta's Platform Terms and your investigation's authorization.

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `INSTAGRAM_ACCESS_TOKEN` | Yes | Access token for the app's Instagram professional account, with the permissions business discovery needs. |
| `INSTAGRAM_BUSINESS_ACCOUNT_ID` | Yes | Numeric Instagram user id of that professional account. |
| `INSTAGRAM_GRAPH_API_VERSION` | No | Graph API version, such as `v23.0`. Defaults to `v23.0`. |

Access tokens expire. When one does, lookups return `502` asking for a new token.

## Request

```
GET https://graph.facebook.com/{version}/{INSTAGRAM_BUSINESS_ACCOUNT_ID}
    ?fields=business_discovery.username({username}){id,username,name,biography,website,profile_picture_url,followers_count,follows_count,media_count}
    &access_token=...
```

The username is validated before the request: 1 to 30 letters, digits, periods and underscores, with no period at either end and no two periods in a row. Instagram pages such as `/p/...` and `/explore/...` are refused as profile URLs.

## Profile record

| Contract field | Business discovery field |
| --- | --- |
| `id` | `id` |
| `username` | `username` |
| `name` | `name` |
| `bio` | `biography` |
| `website` | `website` |
| `profile_image_url` | `profile_picture_url` |
| `metrics` | `followers_count`, `follows_count`, `media_count` |
| `profile_url` | `https://www.instagram.com/{username}/` |

Business discovery does not return `location`, `profile_banner_url`, `created_at`, `verified` or `protected`, so they are `null`. The platform-specific field `account_type` is always `professional`.

## Errors

| Graph API response | Contract error | HTTP status |
| --- | --- | --- |
| Error code `110` or subcode `2207013` (no professional account with that username) | `ProfileNotFound` | 404 |
| HTTP 429, or error code `4`, `17`, `32` or `613` | `ProviderRateLimited` | 429 |
| HTTP 401, or error code `102` or `190` (invalid or expired token) | `ProviderAccessRejected` | 502 |
| HTTP 403, or error code `3`, `10` or `200`–`299` (missing permission) | `ProviderAccessRejected` | 502 |
| Any other error, or no response | `ProviderUnavailable` | 502 |
| `INSTAGRAM_ACCESS_TOKEN` or `INSTAGRAM_BUSINESS_ACCOUNT_ID` missing, or the id is not numeric | `ProviderNotConfigured` | 503 |

## To confirm in #5

- The Graph API version to pin, and whether `access_token` as a query parameter or an `Authorization` header is preferred.
- The exact error code and subcode for personal or missing accounts.
- Whether `appsecret_proof` should be required for the app.
- The permissions and app review the token needs, and the token's lifetime.
- The business discovery rate limits.
