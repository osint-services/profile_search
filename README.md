# profile_search

`profile_search` is an OSINT microservice that looks up the public profile at a given URL and returns its metadata. Each platform is served by a provider that follows the [social profile provider contract](docs/provider-contract.md). X profiles come from the [X API](https://docs.x.com/x-api/users/lookup/introduction). Instagram professional accounts come from the optional [Instagram provider](docs/instagram-provider.md).

## Requirements
- Python 3.11 or higher

### Tech Stack
- [FastAPI](https://fastapi.tiangolo.com/)
- [HTTPX](https://www.python-httpx.org/)
- [python-dotenv](https://saurabh-kumar.com/python-dotenv/)

### Setup
1. Create a Python virtual environment: `python -m venv .venv`
2. Activate the virtual environment: `source .venv/bin/activate`
3. Install dependencies: `pip install -r requirements.txt`
4. Copy the environment file template: `cp .env.example .env`
5. Add your X API bearer token to `.env` using the `TWEEPY_BEARER_TOKEN` variable.
6. Optionally, set `INSTAGRAM_ACCESS_TOKEN` and `INSTAGRAM_BUSINESS_ACCOUNT_ID` to enable [Instagram lookups](docs/instagram-provider.md).

### Run the app
From the repository root, start the FastAPI server:

```bash
fastapi dev server.py
```

### API Usage
Send a GET request to the `/focus` endpoint with a `url` query parameter.

Example:

```bash
curl "http://127.0.0.1:8000/focus?url=https://twitter.com/Twitter"
```

The service returns a [normalized profile record](docs/provider-contract.md#profile-record) for the URL, including its `platform` and canonical `profile_url`. URLs on hosts that no provider owns return HTTP 400. `GET /healthz` reports liveness. `GET /readyz` reports each provider's configuration and returns HTTP 503 when no provider is configured.

Provider failures are returned as actionable HTTP responses. For example, depleted X API credits return `402`, rate limiting returns `429`, invalid project access returns `502`, and a missing profile returns `404`. The response detail explains the corrective action without exposing credentials or raw provider internals.
