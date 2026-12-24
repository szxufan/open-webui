"""Subagent V2 CRUD, ownership, and management router contracts."""

import importlib
import sys
from contextlib import asynccontextmanager
from types import ModuleType, SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import subagent_v2 as models
from open_webui.models.subagent_v2 import SubagentV2, SubagentV2Session

USER = 'user-1'
OTHER = 'user-2'


@pytest_asyncio.fixture
async def api(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[SubagentV2.__table__, SubagentV2Session.__table__],
        )
    session = AsyncSession(engine, expire_on_commit=False)

    @asynccontextmanager
    async def context(db=None):
        yield session

    monkeypatch.setattr(models, 'get_async_db_context', context)

    auth = ModuleType('open_webui.utils.auth')
    auth.get_verified_user = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, 'open_webui.utils.auth', auth)
    router_module = importlib.import_module('open_webui.routers.subagent_v2')

    folders = {
        'FA': SimpleNamespace(
            id='FA', user_id=USER, name='Folder A', data={'system_prompt': 'prompt A'}, meta={'icon': 'A'}
        ),
        'FB': SimpleNamespace(id='FB', user_id=USER, name='Folder B', data={}, meta={}),
        'FOREIGN': SimpleNamespace(id='FOREIGN', user_id=OTHER, name='Foreign', data={}, meta={}),
    }

    async def get_folder(folder_id, user_id):
        folder = folders.get(folder_id)
        return folder if folder and folder.user_id == user_id else None

    monkeypatch.setattr(router_module.Folders, 'get_folder_by_id_and_user_id', get_folder)

    access = ModuleType('open_webui.utils.models')

    async def filtered(items, user):
        return items

    access.get_filtered_models = filtered
    monkeypatch.setitem(sys.modules, 'open_webui.utils.models', access)

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(MODELS={'m': {'id': 'm'}})))
    yield SimpleNamespace(
        module=router_module,
        session=session,
        request=request,
        user=SimpleNamespace(id=USER, role='admin'),
        other=SimpleNamespace(id=OTHER, role='admin'),
    )
    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_crud_isolated_by_user_and_definition_delete_keeps_sessions(api):
    module = api.module
    created = await module.create_subagent(
        models.SubagentV2Form(
            name=' Researcher ',
            description='research',
            model_id='m',
            folder_id='FB',
            allowed_folder_ids=['FA', 'FA'],
        ),
        api.request,
        api.user,
    )
    assert created.name == 'Researcher'
    assert created.allowed_folder_ids == ['FA']
    assert created.system_prompt is None

    # Another user cannot read, update, list or delete it even with the exact ID.
    assert await module.list_subagents(api.request, api.other) == []
    for call in (
        lambda: module.get_subagent(created.id, api.request, api.other),
        lambda: module.update_subagent(created.id, models.SubagentV2UpdateForm(name='stolen'), api.request, api.other),
        lambda: module.delete_subagent(created.id, api.request, api.other),
    ):
        with pytest.raises(HTTPException) as error:
            await call()
        assert error.value.status_code == 404

    updated = await module.update_subagent(
        created.id,
        models.SubagentV2UpdateForm(allowed_folder_ids=['FA']),
        api.request,
        api.user,
    )
    assert updated.allowed_folder_ids == ['FA']

    await module.subagent_v2_sessions.create_session(
        id='s1',
        user_id=USER,
        agent_id=created.id,
        agent_name=created.name,
        chat_id='chat-1',
        source_folder_id='FA',
        target_folder_id='FB',
        status='completed',
    )
    assert len(await module.list_subagent_sessions(created.id, api.request, api.user)) == 1

    assert (await module.delete_subagent(created.id, api.request, api.user))['status'] is True
    assert await module.list_subagents(api.request, api.user) == []
    # Historical execution relation survives definition deletion.
    assert await module.subagent_v2_sessions.get_session('s1', USER) is not None
    remaining = await module.list_subagent_sessions(created.id, api.request, api.user)
    assert len(remaining) == 1 and remaining[0].agent_name == 'Researcher'
    all_remaining = await module.list_all_subagent_sessions(api.request, user=api.user)
    assert len(all_remaining) == 1
    assert await module.list_all_subagent_sessions(api.request, user=api.other) == []


@pytest.mark.asyncio
async def test_folder_ownership_and_management_only_api(api):
    module = api.module
    form = models.SubagentV2Form(name='Invalid', model_id='m', folder_id='FB', allowed_folder_ids=['FOREIGN'])
    with pytest.raises(HTTPException) as error:
        await module.create_subagent(form, api.request, api.user)
    assert error.value.status_code == 400

    # Explicitly no user-created session or manual communication endpoint.
    endpoints = {(next(iter(route.methods)), route.path) for route in module.router.routes}
    assert endpoints == {
        ('GET', ''),
        ('POST', ''),
        ('GET', '/sessions'),
        ('GET', '/{agent_id}'),
        ('PUT', '/{agent_id}'),
        ('DELETE', '/{agent_id}'),
        ('GET', '/{agent_id}/sessions'),
    }


@pytest.mark.asyncio
async def test_user_feature_permission_is_enforced(api, monkeypatch):
    access_control = ModuleType('open_webui.utils.access_control')

    async def deny(*args, **kwargs):
        return False

    access_control.has_permission = deny
    monkeypatch.setitem(sys.modules, 'open_webui.utils.access_control', access_control)

    class ConfigStub:
        @staticmethod
        async def get(key):
            return {}

    monkeypatch.setattr(api.module, 'Config', ConfigStub)
    user = SimpleNamespace(id=USER, role='user')
    with pytest.raises(HTTPException) as error:
        await api.module.list_subagents(api.request, user)
    assert error.value.status_code == 403


def test_all_subagent_v2_annotations_resolve():
    import types
    import typing

    classes = (
        models.SubagentV2s,
        models.SubagentV2Sessions,
        models.SubagentV2Form,
        models.SubagentV2UpdateForm,
        models.SubagentV2Model,
        models.SubagentV2SessionModel,
    )
    for cls in classes:
        typing.get_type_hints(cls)
        for fn in vars(cls).values():
            if isinstance(fn, types.FunctionType):
                typing.get_type_hints(fn)


@pytest.mark.asyncio
async def test_feature_switches_crud_and_defaults(api):
    module = api.module
    base = models.SubagentV2Form(name='Capabilities', model_id='m', folder_id='FB')
    defaults = await module.create_subagent(base, api.request, api.user)
    for field in (
        'web_search_enabled',
        'image_generation_enabled',
        'video_generation_enabled',
        'code_interpreter_enabled',
    ):
        assert getattr(defaults, field) is False

    enabled = await module.update_subagent(
        defaults.id,
        models.SubagentV2UpdateForm(
            web_search_enabled=True,
            image_generation_enabled=True,
            video_generation_enabled=True,
            code_interpreter_enabled=True,
        ),
        api.request,
        api.user,
    )
    for field in (
        'web_search_enabled',
        'image_generation_enabled',
        'video_generation_enabled',
        'code_interpreter_enabled',
    ):
        assert getattr(enabled, field) is True

    partial = await module.update_subagent(
        defaults.id,
        models.SubagentV2UpdateForm(video_generation_enabled=False),
        api.request,
        api.user,
    )
    assert partial.video_generation_enabled is False
    assert partial.web_search_enabled is True
    assert partial.image_generation_enabled is True
    assert partial.code_interpreter_enabled is True
