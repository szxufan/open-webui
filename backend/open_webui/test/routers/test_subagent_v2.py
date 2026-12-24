"""HTTP-level tests for the isolated Subagent V2 management API."""

import importlib
import sys
from contextlib import asynccontextmanager
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import folders as folders_module
from open_webui.models import subagent_v2 as models
from open_webui.models.folders import Folder
from open_webui.models.subagent_v2 import SubagentV2, SubagentV2Session


@pytest.mark.asyncio
async def test_http_crud_isolation_and_folder_ownership(tmp_path, monkeypatch):
    engine = create_async_engine(f'sqlite+aiosqlite:///{(tmp_path / "agents.db").as_posix()}')
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Folder.__table__, SubagentV2.__table__, SubagentV2Session.__table__],
        )

    @asynccontextmanager
    async def context(db=None):
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(models, 'get_async_db_context', context)
    monkeypatch.setattr(folders_module, 'get_async_db_context', context)

    async with AsyncSession(engine) as session:
        session.add_all(
            [
                Folder(
                    id='fa', user_id='u1', name='FA', data={'system_prompt': 'A'}, meta={}, created_at=1, updated_at=1
                ),
                Folder(id='fb', user_id='u1', name='FB', data={}, meta={}, created_at=1, updated_at=1),
                Folder(id='foreign', user_id='u2', name='Other', data={}, meta={}, created_at=1, updated_at=1),
            ]
        )
        await session.commit()

    auth = ModuleType('open_webui.utils.auth')
    current_user = SimpleNamespace(id='u1', role='admin')
    auth.get_verified_user = lambda: current_user
    monkeypatch.setitem(sys.modules, 'open_webui.utils.auth', auth)

    access = ModuleType('open_webui.utils.models')

    async def filtered(items, user):
        return items

    access.get_filtered_models = filtered
    monkeypatch.setitem(sys.modules, 'open_webui.utils.models', access)

    from open_webui.routers import subagent_v2 as router_module

    router_module = importlib.reload(router_module)
    app = FastAPI()
    app.state.MODELS = {'m': {'id': 'm'}}
    app.include_router(router_module.router, prefix='/api/v2/subagents')

    def override_user():
        return current_user

    # Reloaded router captures auth.get_verified_user as its dependency callable.
    app.dependency_overrides[auth.get_verified_user] = override_user

    try:
        with TestClient(app) as client:
            created = client.post(
                '/api/v2/subagents',
                json={
                    'name': 'Reviewer',
                    'description': 'reviews',
                    'model_id': 'm',
                    'folder_id': 'fb',
                    'allowed_folder_ids': ['fa'],
                },
            )
            assert created.status_code == 201, created.text
            agent_id = created.json()['id']

            current_user = SimpleNamespace(id='u2', role='admin')
            assert client.get('/api/v2/subagents').json() == []
            assert client.get(f'/api/v2/subagents/{agent_id}').status_code == 404
            assert client.delete(f'/api/v2/subagents/{agent_id}').status_code == 404

            forbidden = client.post(
                '/api/v2/subagents',
                json={'name': 'x', 'model_id': 'm', 'folder_id': 'fb', 'allowed_folder_ids': ['fa']},
            )
            assert forbidden.status_code == 400

            current_user = SimpleNamespace(id='u1', role='admin')
            assert client.get(f'/api/v2/subagents/{agent_id}').json()['folder_name'] == 'FB'
            assert client.get(f'/api/v2/subagents/{agent_id}/sessions').json() == []
            await models.subagent_v2_sessions.create_session(
                id='http-s1',
                user_id='u1',
                agent_id=agent_id,
                agent_name='Reviewer',
                chat_id='http-c1',
                source_folder_id='fa',
                target_folder_id='fb',
            )
            filtered = client.get(f'/api/v2/subagents/sessions?agent_id={agent_id}').json()
            assert len(filtered) == 1 and filtered[0]['agent_name'] == 'Reviewer'

            current_user = SimpleNamespace(id='u2', role='admin')
            assert client.get(f'/api/v2/subagents/sessions?agent_id={agent_id}').json() == []

            current_user = SimpleNamespace(id='u1', role='admin')
            assert client.delete(f'/api/v2/subagents/{agent_id}').status_code == 200
            # Both global and legacy session URLs retain the historical snapshot after definition deletion.
            assert len(client.get(f'/api/v2/subagents/sessions?agent_id={agent_id}').json()) == 1
            assert len(client.get(f'/api/v2/subagents/{agent_id}/sessions').json()) == 1
    finally:
        await engine.dispose()
