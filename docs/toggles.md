# Feature toggles

Eifo hosts mifal's feature-toggle contract, so a feature can be switched **Off**,
**Testers** or **On** from mifal's Toggles page without a deploy.

## States

| State | On for |
|---|---|
| `off` | nobody (the default for a new toggle) |
| `testers` | callers whose address is on the testers list |
| `on` | everybody |

A name that does not exist is off.

## Environment

Set these where the API runs (`.env` next to `docker-compose.yml`; `.env.example`
lists them with no values). Never commit values.

| Variable | Meaning |
|---|---|
| `MIFAL_ADMIN_TOKEN` | Bearer token for every `/__mifal/` endpoint except `POST /session`. Unset: all of them answer 401. |
| `MIFAL_SMOKE_TOKEN` | Bearer token for `POST /__mifal/session` (the smoke tests). Unset: it answers 401. |
| `MIFAL_TRUSTED_PROXIES` | Comma-separated addresses or CIDRs of the reverse proxies allowed to name the client in `X-Forwarded-For`. Unset: the TCP peer is the client. |

The client address is the TCP peer, unless the peer is a trusted proxy; then
`X-Forwarded-For` is walked from the right and the first hop that is not itself
trusted is the client. These variables are separate from `EIFO_TRUSTED_PROXIES`
(which governs uvicorn and the rate limiter). If you set `EIFO_TRUSTED_PROXIES`,
set `MIFAL_TRUSTED_PROXIES` to the same proxies.

## Endpoints

Under `/__mifal` (not under `/api/v1`; the proxy must pass it to the API). Every
response is `Cache-Control: no-store`. Errors: `401` bad or missing token, `403`
address not allowed, `404` unknown toggle, `422` invalid body.

| Endpoint | Purpose |
|---|---|
| `GET /toggles` | all toggles |
| `PUT /toggles/{name}` | upsert `{state?, description?, ticket?, pr?}`; new toggles start `off`; header `X-Mifal-Actor` is recorded |
| `GET /toggles/{name}/history` | changes, newest first |
| `GET /testers` / `PUT /testers` | the testers list `{testers: [{ip, label}]}` |
| `GET /whoami` | `{ip}`: the client address after the proxy rules |
| `POST /session` | a session for the smoke user. Needs the **smoke** token and a client address on the testers list. Every use is logged with the address, never the token. |

Admin endpoints take `Authorization: Bearer <MIFAL_ADMIN_TOKEN>`; the comparison
is constant-time.

### The smoke user

`POST /__mifal/session` signs in a dedicated account (`auth_subject`
`mifal-smoke`, no email, so never an administrator) and returns
`{"user", "cookie": {"name", "value"}, "csrf_token"}`. Send the cookie as
`eifo_session=<value>` and the CSRF token as `X-CSRF-Token` on writes.

## In code

```python
from eifo_api.toggles import is_on


@router.get("/thing")
def thing(request: Request) -> ...:
    if is_on(request, "eifo-123-new-thing"):
        ...  # new path
    ...  # old path stays the default
```

## For the web app

`GET /api/v1/features` is public (it works on a members-only instance too) and
answers `{"features": ["name", ...]}`: the toggles on for the caller, by the same
address rules. `web/js/features.js` loads it once at startup (`loadFeatures()`)
and answers `hasFeature(name)`; a failed request means no features.

## Toggles in use

| Name | Gates |
|---|---|
| `eifo-193-chat` | The chat assistant: `POST /api/v1/me/chat/turns` and `GET /api/v1/me/chat/config`. Created **Off** on deploy; off, both answer 404 (to anonymous callers too), and a turn already running stops at its next step. |
| `eifo-193-chat-debug` | The chat debug panel: under each answer, an administrator sees the turn's model steps, tool calls, results and why it ended (a `debug` SSE event, and a trace stored on the turn). Created **Off** on deploy. Needs `eifo-193-chat` too, and the caller must be an administrator: a tester who is not one never gets it. Off, nothing extra is sent, stored or logged. |

## Storage

Three tables, created by migration `0035_feature_toggles`: `feature_toggles`,
`feature_toggle_history`, `feature_testers`.
