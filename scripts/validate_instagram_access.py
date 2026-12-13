#!/usr/bin/env python3
"""Validate Instagram Graph API access for the Instagram profile provider.

Run this with credentials for an Instagram professional account you control,
against accounts you are authorized to look up. It checks what
osint-services/profile_search#5 asks to confirm, compares Meta's real
responses with what providers/instagram.py expects, and can save sanitized
responses as the provider's test fixtures.

Requests go only to graph.facebook.com. The access token and app secret are
never printed or written to disk.

Usage, from the repository root (the checkout directory must be named
profile_search, as for the tests):

    export INSTAGRAM_ACCESS_TOKEN=...          # token for your professional account
    export INSTAGRAM_BUSINESS_ACCOUNT_ID=...   # that account's numeric id
    export INSTAGRAM_APP_SECRET=...            # optional, to test appsecret_proof
    python scripts/validate_instagram_access.py \\
        --business-username SOME_BUSINESS_ACCOUNT \\
        [--personal-username A_PERSONAL_TEST_ACCOUNT] \\
        [--write-fixtures] [--report report.json]

Exit status is 0 when no check failed, 1 when one did, 2 on bad arguments.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

REPO = Path(__file__).resolve().parents[1]
if str(REPO.parent) not in sys.path:
    sys.path.insert(0, str(REPO.parent))

# pylint: disable=wrong-import-position
from profile_search.providers import base as contract
from profile_search.providers import instagram

GRAPH_HOST = "https://graph.facebook.com"
FIXTURE_DIR = REPO / "tests" / "fixtures" / "instagram"
FIXTURE_USERNAME = "fixture.studio"
USAGE_HEADERS = ("x-app-usage", "x-business-use-case-usage", "x-ad-account-usage")

# The synthetic values the provider tests expect in business_discovery.json.
SYNTHETIC_DISCOVERY = {
    "id": "17841400000000001",
    "username": FIXTURE_USERNAME,
    "name": "Fixture Studio",
    "biography": "Synthetic business account used in tests.",
    "website": "https://example.com/",
    "profile_picture_url": "https://example.com/avatar.jpg",
    "followers_count": 1520,
    "follows_count": 87,
    "media_count": 42,
}
SYNTHETIC_ACCOUNT_ID = "17841400000000000"


@dataclass
class Check:
    name: str
    status: str  # pass, fail, info or skip
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Settings:
    token: str
    account_id: str
    version: str
    app_secret: str | None = None


class Redactor:
    """Remove secrets and identifying values from text before it is shown."""

    def __init__(self, *secret_values: str | None) -> None:
        self.values = sorted({value for value in secret_values if value}, key=len, reverse=True)

    def __call__(self, text: Any) -> str:
        text = str(text)
        for value in self.values:
            text = text.replace(value, "[redacted]")
        return text


class Graph:
    def __init__(self, client: httpx.Client, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    def proof(self, token: str) -> str | None:
        if not self.settings.app_secret:
            return None
        return instagram.appsecret_proof(token, self.settings.app_secret)

    def get(
        self,
        path: str,
        fields: str,
        *,
        token: str | None = None,
        token_in_header: bool = False,
        with_proof: bool = True,
    ) -> httpx.Response:
        token = self.settings.token if token is None else token
        params = {"fields": fields}
        headers = {}
        if token_in_header:
            headers["Authorization"] = f"Bearer {token}"
        else:
            params["access_token"] = token
        proof = self.proof(token) if with_proof else None
        if proof:
            params["appsecret_proof"] = proof
        return self.client.get(
            f"{GRAPH_HOST}/{self.settings.version}/{path}", params=params, headers=headers, timeout=20
        )

    def discovery(self, username: str, **kwargs: Any) -> httpx.Response:
        return self.get(
            self.settings.account_id,
            f"business_discovery.username({username}){{{instagram.DISCOVERY_FIELDS}}}",
            **kwargs,
        )


def body(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def error_summary(response: httpx.Response) -> dict[str, Any]:
    error = body(response).get("error") or {}
    return {
        "http_status": response.status_code,
        "code": error.get("code"),
        "error_subcode": error.get("error_subcode"),
        "type": error.get("type"),
    }


def usage(response: httpx.Response) -> dict[str, str]:
    return {name: response.headers[name] for name in USAGE_HEADERS if name in response.headers}


def sanitize_text(text: str, usernames: list[str]) -> str:
    for username in sorted(filter(None, usernames), key=len, reverse=True):
        text = re.sub(re.escape(username), FIXTURE_USERNAME, text, flags=re.IGNORECASE)
    return re.sub(r"\d{5,}", lambda match: "0" * len(match.group()), text)


def placeholder(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return 0
    if isinstance(value, float):
        return 0.0
    if isinstance(value, str):
        return "redacted"
    if isinstance(value, list):
        return []
    if isinstance(value, dict):
        return {key: placeholder(item) for key, item in value.items()}
    return None


def sanitize_discovery(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the response's shape, replacing every value with a synthetic one."""
    profile = payload.get("business_discovery") or {}
    sanitized = {
        key: SYNTHETIC_DISCOVERY[key] if key in SYNTHETIC_DISCOVERY else placeholder(value)
        for key, value in profile.items()
    }
    result: dict[str, Any] = {"business_discovery": sanitized}
    if "id" in payload:
        result["id"] = SYNTHETIC_ACCOUNT_ID
    return result


def sanitize_error(payload: dict[str, Any], usernames: list[str]) -> dict[str, Any]:
    error = dict(payload.get("error") or {})
    for key in ("message", "error_user_title", "error_user_msg"):
        if isinstance(error.get(key), str):
            error[key] = sanitize_text(error[key], usernames)
    if "fbtrace_id" in error:
        error["fbtrace_id"] = "FIXTURE"
    return {"error": error}


def adapter_error(response: httpx.Response) -> str:
    return type(instagram.error_for_response(response)).__name__


def check_own_account(graph: Graph) -> tuple[Check, httpx.Response]:
    response = graph.get(graph.settings.account_id, "id,username")
    data = {"served_version": response.headers.get("facebook-api-version"), "usage": usage(response)}
    if response.is_success and str(body(response).get("id")) == graph.settings.account_id:
        return Check("own account", "pass", "The token can read the configured professional account.", data), response
    data.update(error_summary(response))
    detail = (
        "The token cannot read INSTAGRAM_BUSINESS_ACCOUNT_ID. Check that the id is the Instagram professional "
        "account's id and that the token belongs to it."
    )
    if response.is_error:
        error = instagram.error_for_response(response)
        # A token, appsecret_proof or rate-limit problem has its own, more precise fix.
        if isinstance(error, (contract.ProviderAccessRejected, contract.ProviderRateLimited)):
            detail = str(error)
    return Check("own account", "fail", detail, data), response


def check_discovery(graph: Graph, username: str) -> tuple[Check, httpx.Response]:
    response = graph.discovery(username)
    data = {"served_version": response.headers.get("facebook-api-version"), "usage": usage(response)}
    profile = body(response).get("business_discovery")
    if not response.is_success or not isinstance(profile, dict):
        data.update(error_summary(response))
        data["adapter_maps_to"] = adapter_error(response) if not response.is_success else "ProfileNotFound"
        return Check(
            "business discovery",
            "fail",
            f"Business discovery did not return the account. Use a business or creator account you are "
            f"authorized to look up. The adapter maps this response to {data['adapter_maps_to']}.",
            data,
        ), response
    requested = instagram.DISCOVERY_FIELDS.split(",")
    data["fields_returned"] = sorted(profile)
    data["fields_missing"] = [name for name in requested if name not in profile]
    data["fields_unexpected"] = sorted(set(profile) - set(requested))
    detail = "Business discovery returned the account."
    if data["fields_missing"]:
        detail += f" Fields not returned (allowed when the account has no value): {', '.join(data['fields_missing'])}."
    return Check("business discovery", "pass", detail, data), response


def check_adapter(settings: Settings, username: str, get: Callable[..., httpx.Response]) -> Check:
    environment = {
        "INSTAGRAM_ACCESS_TOKEN": settings.token,
        "INSTAGRAM_BUSINESS_ACCOUNT_ID": settings.account_id,
        "INSTAGRAM_GRAPH_API_VERSION": settings.version,
        "INSTAGRAM_APP_SECRET": settings.app_secret,
    }
    previous = {name: os.environ.get(name) for name in environment}
    original_get = httpx.get
    for name, value in environment.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    httpx.get = get
    try:
        provider = instagram.InstagramProfileProvider()
        record = provider.lookup(provider.parse_profile_url(f"https://www.instagram.com/{username}/"))
    except contract.ProfileLookupError as exc:
        return Check("adapter lookup", "fail", f"The adapter raised {type(exc).__name__}: {exc}")
    finally:
        httpx.get = original_get
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    present = sorted(key for key, value in record.items() if value is not None)
    ok = record["platform"] == "instagram" and record["username"].lower() == username.lower()
    return Check(
        "adapter lookup",
        "pass" if ok else "fail",
        "The adapter returned a normalized Instagram profile." if ok else "The adapter returned an unexpected record.",
        {"fields_with_values": present},
    )


def check_error_case(name: str, response: httpx.Response, expected: type, explanation: str) -> Check:
    data = error_summary(response)
    data["adapter_maps_to"] = adapter_error(response) if not response.is_success else "no error"
    if response.is_success:
        return Check(name, "fail", f"Expected an error ({explanation}) but the request succeeded.", data)
    if data["adapter_maps_to"] == expected.__name__:
        return Check(name, "pass", f"{explanation} maps to {expected.__name__} as the adapter expects.", data)
    return Check(
        name,
        "fail",
        f"{explanation} returned code {data['code']} subcode {data['error_subcode']}, which the adapter maps to "
        f"{data['adapter_maps_to']} instead of {expected.__name__}. Update the codes in providers/instagram.py.",
        data,
    )


def check_header_auth(graph: Graph, username: str) -> Check:
    response = graph.discovery(username, token_in_header=True)
    accepted = response.is_success and isinstance(body(response).get("business_discovery"), dict)
    data = {} if accepted else error_summary(response)
    return Check(
        "token in Authorization header",
        "info",
        "Accepted: the adapter could send the token in a header instead of the URL."
        if accepted
        else "Not accepted: keep sending the token as the access_token parameter.",
        data,
    )


def check_appsecret_proof(graph: Graph, username: str, without_proof_succeeded: bool) -> Check:
    if not graph.settings.app_secret:
        return Check(
            "appsecret_proof",
            "info",
            "Calls without appsecret_proof succeeded, so the app does not require it."
            if without_proof_succeeded
            else "Set INSTAGRAM_APP_SECRET to test whether calls with appsecret_proof succeed.",
        )
    with_proof = graph.discovery(username)
    without = graph.discovery(username, with_proof=False)
    data = {"with_proof": with_proof.status_code, "without_proof": without.status_code}
    if with_proof.is_success and not without.is_success:
        detail = ("The app requires appsecret_proof. The adapter sends it when INSTAGRAM_APP_SECRET is set, "
                  "so set it wherever the provider runs.")
        status = "info"
    elif with_proof.is_success:
        detail = ("Calls succeed with and without appsecret_proof. Setting INSTAGRAM_APP_SECRET makes the adapter "
                  "send it; turn on \"Require App Secret\" in the Meta app to enforce it.")
        status = "info"
    else:
        detail = "Calls with appsecret_proof failed. Check INSTAGRAM_APP_SECRET."
        status = "fail"
    return Check("appsecret_proof", status, detail, data)


def check_version(served: str | None, requested: str) -> Check:
    if not served:
        return Check("graph api version", "info", "Meta did not report the version that served the request.")
    if served == requested:
        return Check("graph api version", "pass", f"{requested} is available and served the requests.", {"served": served})
    return Check(
        "graph api version",
        "fail",
        f"Requested {requested} but Meta served {served}, which usually means {requested} is deprecated or "
        f"unknown. Set DEFAULT_GRAPH_API_VERSION in providers/instagram.py to a supported version.",
        {"served": served},
    )


def run(settings: Settings, args: argparse.Namespace, client: httpx.Client) -> tuple[list[Check], dict[str, Any]]:
    graph = Graph(client, settings)
    checks: list[Check] = []
    fixtures: dict[str, Any] = {}
    usernames = [args.business_username, args.personal_username]

    own, own_response = check_own_account(graph)
    checks.append(own)
    if own.status == "fail":
        return checks, fixtures

    discovery, discovery_response = check_discovery(graph, args.business_username)
    checks.append(discovery)
    checks.append(check_version(discovery_response.headers.get("facebook-api-version")
                                or own_response.headers.get("facebook-api-version"), settings.version))
    if discovery.status == "pass":
        fixtures["business_discovery.json"] = sanitize_discovery(body(discovery_response))

        def recorded_get(url: str, **kwargs: Any) -> httpx.Response:
            return client.get(url, **kwargs)

        checks.append(check_adapter(settings, args.business_username, recorded_get))
        checks.append(check_header_auth(graph, args.business_username))
    checks.append(check_appsecret_proof(graph, args.business_username, discovery.status == "pass"))

    if args.personal_username:
        response = graph.discovery(args.personal_username)
        checks.append(check_error_case(
            "personal account", response, contract.ProfileNotFound, "A personal account"))
        if not response.is_success:
            fixtures["error_not_professional.json"] = sanitize_error(body(response), usernames)
    else:
        checks.append(Check("personal account", "skip", "Pass --personal-username to check how personal accounts fail."))

    missing_username = f"zz_unused_{secrets.token_hex(6)}"
    response = graph.discovery(missing_username)
    checks.append(check_error_case("missing account", response, contract.ProfileNotFound, "A username with no account"))
    if not response.is_success:
        fixtures["error_not_found.json"] = sanitize_error(body(response), usernames + [missing_username])

    response = graph.discovery(args.business_username, token="invalid-token-for-validation", with_proof=False)
    checks.append(check_error_case("invalid token", response, contract.ProviderAccessRejected, "An invalid token"))
    if not response.is_success:
        fixtures["error_invalid_token.json"] = sanitize_error(body(response), usernames)

    return checks, fixtures


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--business-username", required=True,
                        help="A business or creator account you are authorized to look up.")
    parser.add_argument("--personal-username",
                        help="Optional personal test account, to check how personal accounts fail.")
    parser.add_argument("--version", default=os.getenv("INSTAGRAM_GRAPH_API_VERSION") or instagram.DEFAULT_GRAPH_API_VERSION,
                        help="Graph API version to test, such as v23.0.")
    parser.add_argument("--write-fixtures", action="store_true",
                        help=f"Write sanitized responses to {FIXTURE_DIR.relative_to(REPO)}.")
    parser.add_argument("--report", type=Path, help="Write the results as JSON to this path.")
    args = parser.parse_args(argv)
    for name in ("business_username", "personal_username"):
        value = getattr(args, name)
        if value is not None and not instagram.USERNAME_PATTERN.fullmatch(value.lstrip("@")):
            parser.error(f"--{name.replace('_', '-')} is not a valid Instagram username")
        if value is not None:
            setattr(args, name, value.lstrip("@"))
    if not instagram.GRAPH_VERSION_PATTERN.fullmatch(args.version):
        parser.error("--version must look like v23.0")
    return args


def settings_from_env(version: str) -> Settings | str:
    token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
    account_id = os.getenv("INSTAGRAM_BUSINESS_ACCOUNT_ID")
    if not token or not account_id:
        return "Set INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_BUSINESS_ACCOUNT_ID before running."
    if not account_id.isdigit():
        return "INSTAGRAM_BUSINESS_ACCOUNT_ID must be the numeric id of your Instagram professional account."
    return Settings(token=token, account_id=account_id, version=version, app_secret=os.getenv("INSTAGRAM_APP_SECRET"))


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    args = parse_args(argv)
    settings = settings_from_env(args.version)
    if isinstance(settings, str):
        print(settings, file=sys.stderr)
        return 2
    redact = Redactor(settings.token, settings.app_secret)
    owns_client = client is None
    client = client or httpx.Client()
    try:
        checks, fixtures = run(settings, args, client)
    except httpx.RequestError as exc:
        print(redact(f"Could not reach graph.facebook.com: {type(exc).__name__}"), file=sys.stderr)
        return 1
    finally:
        if owns_client:
            client.close()

    symbols = {"pass": "PASS", "fail": "FAIL", "info": "INFO", "skip": "SKIP"}
    for check in checks:
        print(redact(f"[{symbols[check.status]}] {check.name}: {check.detail}"))
        for key, value in check.data.items():
            print(redact(f"         {key}: {json.dumps(value)}"))

    if args.write_fixtures:
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        for name, payload in fixtures.items():
            (FIXTURE_DIR / name).write_text(redact(json.dumps(payload, indent=2)) + "\n")
            print(f"Wrote {FIXTURE_DIR.relative_to(REPO) / name}")
    if args.report:
        report = {
            "requested_version": settings.version,
            "checks": [asdict(check) for check in checks],
        }
        args.report.write_text(redact(json.dumps(report, indent=2)) + "\n")
        print(f"Wrote {args.report}")

    return 1 if any(check.status == "fail" for check in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
