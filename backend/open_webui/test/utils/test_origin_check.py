"""Origin check is opt-in via ENABLE_ORIGIN_CHECK (off by default)."""

import pytest
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.types import Scope

from open_webui.routers import mfa as mfa_router
from open_webui.utils import sessions
from open_webui.utils.asgi_middleware import AppHTTPMiddleware


def make_scope(headers=None, path='/api/v1/chat/completions') -> Scope:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': 'POST',
        'scheme': 'http',
        'path': path,
        'raw_path': path.encode(),
        'query_string': b'',
        'root_path': '',
        'headers': raw_headers,
        'client': ('127.0.0.1', 12345),
        'server': ('127.0.0.1', 8080),
    }


async def dummy_app(scope, receive, send):
    await JSONResponse({'ok': True})(scope, receive, send)


async def run_asgi(app, scope) -> int:
    messages = []

    async def receive():
        return {'type': 'http.request', 'body': b'{}', 'more_body': False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    return next(m['status'] for m in messages if m['type'] == 'http.response.start')


async def fake_load_challenge(*args, **kwargs):
    raise HTTPException(status_code=401, detail='no challenge')


def test_env_default_is_off():
    from open_webui.env import ENABLE_ORIGIN_CHECK

    assert ENABLE_ORIGIN_CHECK is False


@pytest.mark.asyncio
async def test_default_off_allows_cross_origin_requests(monkeypatch):
    monkeypatch.setattr(sessions, 'ENABLE_ORIGIN_CHECK', False)
    monkeypatch.setattr(mfa_router, 'ENABLE_ORIGIN_CHECK', False)
    mw = AppHTTPMiddleware(dummy_app)

    for headers in [
        {'origin': 'https://proxy.example', 'cookie': 'token=abc'},
        {'origin': 'null', 'sec-fetch-site': 'cross-site', 'cookie': 'token=abc'},
        {'origin': 'https://proxy.example', 'sec-fetch-site': 'cross-site'},
    ]:
        path = '/api/v1/auths/signin' if 'cookie' not in headers else '/api/v1/chat/completions'
        assert await run_asgi(mw, make_scope(headers, path)) == 200

    await sessions.require_same_origin(Request(make_scope({'origin': 'https://proxy.example'})))

    monkeypatch.setattr(mfa_router.mfa, 'load_challenge', fake_load_challenge)
    mfa_req = Request(make_scope({'origin': 'https://proxy.example'}, '/api/v1/auths/mfa/challenge'))
    resp = await mfa_router.get_mfa_challenge(mfa_req, Response())
    assert resp.status_code != 403


@pytest.mark.asyncio
async def test_opt_in_true_blocks_cross_origin_requests(monkeypatch):
    monkeypatch.setattr(sessions, 'ENABLE_ORIGIN_CHECK', True)
    monkeypatch.setattr(mfa_router, 'ENABLE_ORIGIN_CHECK', True)
    mw = AppHTTPMiddleware(dummy_app)

    assert await run_asgi(mw, make_scope({'origin': 'https://other.example', 'cookie': 'token=abc'})) == 403
    assert (
        await run_asgi(
            mw, make_scope({'origin': 'http://127.0.0.1:8080', 'sec-fetch-site': 'same-origin', 'cookie': 'token=abc'})
        )
        == 200
    )

    with pytest.raises(HTTPException) as exc:
        await sessions.require_same_origin(Request(make_scope({'origin': 'https://other.example'})))
    assert exc.value.status_code == 403

    mfa_req = Request(make_scope({'origin': 'https://other.example'}, '/api/v1/auths/mfa/challenge'))
    with pytest.raises(HTTPException) as exc_mfa:
        await mfa_router.get_mfa_challenge(mfa_req, Response())
    assert exc_mfa.value.status_code == 403
