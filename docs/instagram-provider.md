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
| `INSTAGRAM_APP_SECRET` | No | Secret of the Meta app that issued the token. When set, every request carries `appsecret_proof`. Required if the app has "Require App Secret" turned on. |

Access tokens expire. When one does, lookups return `502` asking for a new token.

Setting `INSTAGRAM_APP_SECRET` is recommended. With the proof sent on every call and "Require App Secret" turned on in the Meta app's advanced settings, a leaked access token cannot be used without the secret. The secret itself is never sent: `appsecret_proof` is the HMAC-SHA256 of the access token, keyed with the app secret.

## Request

```
GET https://graph.facebook.com/{version}/{INSTAGRAM_BUSINESS_ACCOUNT_ID}
    ?fields=business_discovery.username({username}){id,username,name,biography,website,profile_picture_url,followers_count,follows_count,media_count}
    &access_token=...
    &appsecret_proof=...   (only when INSTAGRAM_APP_SECRET is set)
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
| Error code `100` whose message names `appsecret_proof` (proof missing or wrong) | `ProviderAccessRejected`, asking to set or check `INSTAGRAM_APP_SECRET` | 502 |
| Any other error, or no response | `ProviderUnavailable` | 502 |
| `INSTAGRAM_ACCESS_TOKEN` or `INSTAGRAM_BUSINESS_ACCOUNT_ID` missing, or the id is not numeric | `ProviderNotConfigured` | 503 |

## To confirm in #5

- The Graph API version to pin, and whether `access_token` as a query parameter or an `Authorization` header is preferred.
- The exact error code and subcode for personal or missing accounts.
- Whether "Require App Secret" should be turned on for the app. The provider sends `appsecret_proof` when `INSTAGRAM_APP_SECRET` is set.
- The permissions and app review the token needs, and the token's lifetime.
- The business discovery rate limits.

## Validating access

`scripts/validate_instagram_access.py` checks the points above, except permissions, app review and token lifetime, which are read from the app dashboard. It needs a token for an Instagram professional account you control, and it should only look up accounts you are authorized to look up. Requests go only to `graph.facebook.com`. The token and app secret are never printed or written to disk.

```bash
export INSTAGRAM_ACCESS_TOKEN=...
export INSTAGRAM_BUSINESS_ACCOUNT_ID=...
export INSTAGRAM_APP_SECRET=...   # optional; the script and the adapter send appsecret_proof when set
python scripts/validate_instagram_access.py --business-username SOME_BUSINESS_ACCOUNT \
    --personal-username A_PERSONAL_TEST_ACCOUNT --report report.json
```

Run it from a checkout named `profile_search`, as for the tests. It exits with 0 when no check failed, 1 when one did, and 2 on bad arguments or missing credentials.

| Check | Passes when |
| --- | --- |
| own account | The token can read the configured account's id and username. |
| business discovery | The lookup returns every field the provider requests. Extra fields are listed. |
| graph api version | Meta serves the requested version (`--version`, or `INSTAGRAM_GRAPH_API_VERSION`, default `v23.0`). |
| adapter lookup | `InstagramProvider.lookup` returns a profile through the real API. |
| token in Authorization header | Informational: whether Meta also accepts the token as a bearer header. |
| appsecret_proof | With `INSTAGRAM_APP_SECRET` set: calls with the proof succeed, and the report says whether the app also requires it. Fails if calls with the proof are refused. |
| personal account | With `--personal-username`, the error maps to `ProfileNotFound`. |
| missing account | A random unused username maps to `ProfileNotFound`. |
| invalid token | A bad token maps to `ProviderAccessRejected`. |

A failed mapping check reports the code and subcode Meta returned, so `providers/instagram.py` can be updated. The `x-app-usage` and `x-business-use-case-usage` headers are included in the report as a guide to rate limits.

`--write-fixtures` overwrites the synthetic files in `tests/fixtures/instagram/` with the real responses, sanitized: usernames, names, text, URLs, ids and counts are replaced with the canonical fixture values, so the existing tests keep passing. Review the diff before committing it.
