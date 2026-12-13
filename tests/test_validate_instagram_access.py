import hashlib
import hmac
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_instagram_access.py"
spec = importlib.util.spec_from_file_location("validate_instagram_access", SCRIPT)
validator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = validator  # dataclasses looks the module up here
spec.loader.exec_module(validator)

TOKEN = "real-looking-token-0123456789"
SECRET = "app-secret-value"
ACCOUNT = "17841499999999999"
BUSINESS = "acme.coffee"
PERSONAL = "jane.personal"


def proof_for(token):
    return hmac.new(SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()


def graph_handler(*, served_version="v23.0", personal_code=110, personal_subcode=2207013,
                  header_auth=True, require_proof=False):
    seen = []

    def handler(request):
        seen.append(request)
        params = request.url.params
        token = params.get("access_token") or request.headers.get("Authorization", "").removeprefix("Bearer ")
        headers = {"facebook-api-version": served_version, "x-app-usage": '{"call_count":1}'}
        if "Authorization" in request.headers and not header_auth:
            return httpx.Response(400, json={"error": {"code": 104, "type": "OAuthException", "message": "no token"}}, headers=headers)
        if token != TOKEN:
            return httpx.Response(400, json={"error": {
                "message": "Invalid OAuth access token.", "type": "OAuthException", "code": 190, "fbtrace_id": "Abc123"}},
                headers=headers)
        if require_proof and "appsecret_proof" not in params:
            return httpx.Response(400, json={"error": {"code": 100, "type": "GraphMethodException",
                                                       "message": "API calls from the server require an appsecret_proof"}}, headers=headers)
        if "appsecret_proof" in params and params["appsecret_proof"] != proof_for(token):
            return httpx.Response(400, json={"error": {"code": 100, "type": "GraphMethodException",
                                                       "message": "Invalid appsecret_proof provided in the API argument"}}, headers=headers)
        fields = params["fields"]
        if fields == "id,username":
            return httpx.Response(200, json={"id": ACCOUNT, "username": "my.business"}, headers=headers)
        username = fields.split("(", 1)[1].split(")", 1)[0]
        if username == BUSINESS:
            return httpx.Response(200, json={"business_discovery": {
                "id": "17841412345678901", "username": BUSINESS, "name": "Acme Coffee",
                "biography": "Real bio with personal details", "website": "https://acme.example",
                "profile_picture_url": "https://cdn.example/real.jpg", "followers_count": 98765,
                "follows_count": 321, "media_count": 54, "ig_id": 123456789,
            }, "id": ACCOUNT}, headers=headers)
        error = {"message": f"Invalid user id {username} for {ACCOUNT}", "type": "OAuthException",
                 "code": personal_code, "fbtrace_id": "Xyz789"}
        if personal_subcode:
            error["error_subcode"] = personal_subcode
        return httpx.Response(400, json={"error": error}, headers=headers)

    return handler, seen


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", ACCOUNT)
    monkeypatch.delenv("INSTAGRAM_APP_SECRET", raising=False)
    monkeypatch.delenv("INSTAGRAM_GRAPH_API_VERSION", raising=False)


def run(handler, tmp_path, *extra):
    report = tmp_path / "report.json"
    client = httpx.Client(transport=httpx.MockTransport(handler))
    code = validator.main(["--business-username", BUSINESS, "--report", str(report), *extra], client=client)
    return code, json.loads(report.read_text())


def statuses(report):
    return {check["name"]: check["status"] for check in report["checks"]}


@pytest.mark.usefixtures("credentials")
def test_matching_api_passes_every_check(tmp_path, capsys):
    handler, seen = graph_handler()
    code, report = run(handler, tmp_path, "--personal-username", PERSONAL)
    assert code == 0
    assert statuses(report) == {
        "own account": "pass",
        "business discovery": "pass",
        "graph api version": "pass",
        "adapter lookup": "pass",
        "token in Authorization header": "info",
        "appsecret_proof": "info",
        "personal account": "pass",
        "missing account": "pass",
        "invalid token": "pass",
    }
    assert all(request.url.host == "graph.facebook.com" for request in seen)
    discovery = next(check for check in report["checks"] if check["name"] == "business discovery")
    assert discovery["data"]["fields_unexpected"] == ["ig_id"]
    output = capsys.readouterr().out + (tmp_path / "report.json").read_text()
    assert TOKEN not in output


@pytest.mark.usefixtures("credentials")
def test_mismatched_error_codes_fail_with_a_fix(tmp_path):
    handler, _ = graph_handler(personal_code=100, personal_subcode=33)
    code, report = run(handler, tmp_path, "--personal-username", PERSONAL)
    assert code == 1
    personal = next(check for check in report["checks"] if check["name"] == "personal account")
    assert personal["status"] == "fail"
    assert "Update the codes in providers/instagram.py" in personal["detail"]
    assert personal["data"]["code"] == 100


@pytest.mark.usefixtures("credentials")
def test_an_unsupported_version_is_reported(tmp_path):
    handler, _ = graph_handler(served_version="v24.0")
    code, report = run(handler, tmp_path)
    assert code == 1
    assert statuses(report)["graph api version"] == "fail"
    assert statuses(report)["personal account"] == "skip"


def test_a_required_appsecret_proof_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", SECRET)
    handler, seen = graph_handler(require_proof=True)
    code, report = run(handler, tmp_path)
    proof = next(check for check in report["checks"] if check["name"] == "appsecret_proof")
    assert proof["status"] == "info"
    assert "requires appsecret_proof" in proof["detail"]
    assert proof["data"] == {"with_proof": 200, "without_proof": 400}
    # The adapter sends the proof when INSTAGRAM_APP_SECRET is set.
    assert statuses(report)["adapter lookup"] == "pass"
    assert code == 0
    assert SECRET not in json.dumps(report)
    assert all(SECRET not in str(request.url) for request in seen)


def test_a_wrong_app_secret_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "not-the-app-secret")
    handler, _ = graph_handler(require_proof=True)
    code, report = run(handler, tmp_path)
    assert code == 1
    # Every call carries the wrong proof, so the first check fails and names the fix.
    own = report["checks"][0]
    assert (own["name"], own["status"]) == ("own account", "fail")
    assert "Check that INSTAGRAM_APP_SECRET" in own["detail"]
    assert "not-the-app-secret" not in json.dumps(report)


@pytest.mark.usefixtures("credentials")
def test_header_auth_rejection_is_informational(tmp_path):
    handler, _ = graph_handler(header_auth=False)
    code, report = run(handler, tmp_path)
    header = next(check for check in report["checks"] if check["name"] == "token in Authorization header")
    assert header["status"] == "info"
    assert "Not accepted" in header["detail"]
    assert code == 0


@pytest.mark.usefixtures("credentials")
def test_fixtures_are_sanitized(tmp_path, monkeypatch):
    monkeypatch.setattr(validator, "FIXTURE_DIR", tmp_path / "fixtures")
    monkeypatch.setattr(validator, "REPO", tmp_path)
    handler, _ = graph_handler()
    run(handler, tmp_path, "--personal-username", PERSONAL, "--write-fixtures")
    written = {path.name: path.read_text() for path in (tmp_path / "fixtures").iterdir()}
    assert set(written) == {
        "business_discovery.json", "error_not_professional.json", "error_not_found.json", "error_invalid_token.json",
    }
    everything = "".join(written.values())
    for secret in (TOKEN, ACCOUNT, BUSINESS, PERSONAL, "Acme Coffee", "Real bio", "acme.example", "98765", "Xyz789"):
        assert secret not in everything
    discovery = json.loads(written["business_discovery.json"])
    assert discovery["business_discovery"]["username"] == "fixture.studio"
    assert discovery["business_discovery"]["followers_count"] == 1520
    assert discovery["business_discovery"]["ig_id"] == 0
    error = json.loads(written["error_not_professional.json"])["error"]
    assert (error["code"], error["error_subcode"], error["fbtrace_id"]) == (110, 2207013, "FIXTURE")
    assert "fixture.studio" in error["message"]


def test_missing_credentials_and_bad_usernames_stop_early(monkeypatch, capsys):
    monkeypatch.delenv("INSTAGRAM_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", ACCOUNT)
    assert validator.main(["--business-username", BUSINESS]) == 2
    assert "INSTAGRAM_ACCESS_TOKEN" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        validator.main(["--business-username", "name){id}"])
