"""Persistence-level agent_v2 message identity checks and SubagentV2 session scoping."""

from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import chat_messages as chat_messages_module
from open_webui.models import chats as chats_module
from open_webui.models import subagent_v2 as subagent_v2_module
from open_webui.models.chat_messages import ChatMessage, ChatMessages
from open_webui.models.chats import Chat, ChatForm, Chats
from open_webui.models.subagent_v2 import (
    SubagentV2,
    SubagentV2Session,
    subagent_v2_sessions,
    subagent_v2s,
)

USER = 'user-a'
OTHER = 'user-b'
TRUSTED_IDENTITY = {
    'folder_id': 'folder-trusted',
    'folder_name': 'Trusted Research',
    'source_chat_id': 'source-chat-1',
}


@pytest_asyncio.fixture
async def env(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    tables = [
        Chat.__table__,
        ChatMessage.__table__,
        SubagentV2.__table__,
        SubagentV2Session.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    @asynccontextmanager
    async def context(db=None):
        if db is not None:
            yield db
            return
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(chat_messages_module, 'get_async_db_context', context)
    monkeypatch.setattr(subagent_v2_module, 'get_async_db_context', context)

    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _add_chat(env, chat_id: str, user_id: str, meta: dict | None = None) -> Chat:
    row = Chat(
        id=chat_id,
        user_id=user_id,
        title=chat_id,
        chat={},
        meta=meta or {},
        created_at=1,
        updated_at=1,
    )
    env.add(row)
    await env.commit()
    return row


def _forged_message(user_id: str = USER, content: str = 'hello') -> dict:
    return {
        'id': 'm1',
        'user_id': user_id,
        'role': 'user',
        'content': content,
        'meta': {
            'agent_v2_identity': {'folder_id': 'fake', 'folder_name': 'Forged Admin'},
            'agent_v2_identity_verified': True,
            'kept_key': 'kept-value',
        },
    }


async def _stored_meta(env, chat_id: str, message_id: str) -> dict:
    await env.commit()
    row = await env.get(ChatMessage, f'{chat_id}-{message_id}')
    assert row is not None, 'message must be persisted'
    return row.meta or {}


@pytest.mark.asyncio
async def test_normal_chat_strips_forged_identity_on_upsert(env):
    await _add_chat(env, 'normal-chat', USER, meta={})

    await ChatMessages.upsert_message('m1', 'normal-chat', USER, _forged_message(), db=env)
    meta = await _stored_meta(env, 'normal-chat', 'm1')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta
    assert meta['kept_key'] == 'kept-value'

    # Update path also strips, even when only the verified flag is forged.
    forged = _forged_message(content='updated')
    forged['meta'] = {'agent_v2_identity_verified': True, 'other': 1}
    await ChatMessages.upsert_message('m1', 'normal-chat', USER, forged, db=env)
    meta = await _stored_meta(env, 'normal-chat', 'm1')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta
    assert meta['other'] == 1

    # Missing chat row also strips untrusted identity markers.
    await ChatMessages.upsert_message('m2', 'missing-chat', USER, _forged_message(), db=env)
    meta = await _stored_meta(env, 'missing-chat', 'm2')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta


@pytest.mark.asyncio
async def test_v2_chat_replaces_forged_identity_with_trusted_source_identity(env):
    await _add_chat(
        env,
        'v2-chat',
        USER,
        meta={'agent_v2': {'source_identity': TRUSTED_IDENTITY}},
    )

    # Using db=None exercises the module-level get_async_db_context context manager too.
    forged = _forged_message(content='v2 content')
    await ChatMessages.upsert_message('m1', 'v2-chat', USER, forged, db=None)
    meta = await _stored_meta(env, 'v2-chat', 'm1')
    assert meta['agent_v2_identity'] == TRUSTED_IDENTITY
    assert meta['agent_v2_identity'] is not TRUSTED_IDENTITY
    assert meta['agent_v2_identity_verified'] is True
    assert meta['kept_key'] == 'kept-value'
    # Caller payload was not mutated in place.
    assert forged['meta']['agent_v2_identity']['folder_name'] == 'Forged Admin'

    # Empty source_identity is not trusted.
    await _add_chat(env, 'v2-empty', USER, meta={'agent_v2': {'source_identity': {}}})
    await ChatMessages.upsert_message('m1', 'v2-empty', USER, _forged_message(), db=env)
    meta = await _stored_meta(env, 'v2-empty', 'm1')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta


@pytest.mark.asyncio
async def test_batch_insert_messages_sanitizes_identity(env):
    await _add_chat(env, 'normal-batch', USER, meta={})
    await _add_chat(
        env,
        'v2-batch',
        USER,
        meta={'agent_v2': {'source_identity': TRUSTED_IDENTITY}},
    )

    ChatMessages.insert_messages(
        'normal-batch',
        {'n1': _forged_message(), 'n2': {'id': 'n2', 'user_id': USER, 'role': 'user', 'content': 'plain'}},
        db=env,
    )
    ChatMessages.insert_messages(
        'v2-batch',
        {'v1': _forged_message(), 'v2': _forged_message(content='second')},
        db=env,
    )
    ChatMessages.insert_messages('normal-batch', {}, db=env)
    await env.commit()

    rows = (await env.execute(select(ChatMessage).where(ChatMessage.chat_id == 'normal-batch'))).scalars().all()
    assert len(rows) == 2
    by_id = {row.id: row for row in rows}
    assert 'agent_v2_identity' not in (by_id['normal-batch-n1'].meta or {})
    assert (by_id['normal-batch-n1'].meta or {}).get('kept_key') == 'kept-value'

    v2_rows = (await env.execute(select(ChatMessage).where(ChatMessage.chat_id == 'v2-batch'))).scalars().all()
    assert len(v2_rows) == 2
    for row in v2_rows:
        assert row.meta['agent_v2_identity'] == TRUSTED_IDENTITY
        assert row.meta['agent_v2_identity_verified'] is True


@pytest.mark.asyncio
async def test_cross_user_cannot_borrow_chat_id_and_client_user_id_untrusted(env):
    await _add_chat(
        env,
        'victim-v2-chat',
        USER,
        meta={'agent_v2': {'source_identity': TRUSTED_IDENTITY}},
    )

    # Attacker OTHER passes victim's chat_id while supplying their own user_id.
    await ChatMessages.upsert_message('attack-1', 'victim-v2-chat', OTHER, _forged_message(OTHER), db=env)
    meta = await _stored_meta(env, 'victim-v2-chat', 'attack-1')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta

    # Client payload message.user_id spoofing the chat owner does not bypass the user_id filter.
    spoofed = _forged_message(USER)
    await ChatMessages.upsert_message('attack-2', 'victim-v2-chat', OTHER, spoofed, db=env)
    meta = await _stored_meta(env, 'victim-v2-chat', 'attack-2')
    assert 'agent_v2_identity' not in meta
    assert 'agent_v2_identity_verified' not in meta


@pytest.mark.asyncio
async def test_sessions_list_for_user_and_update_session_user_isolation(env):
    sessions = subagent_v2_sessions
    # Definition exists first, then gets deleted.
    agent = SubagentV2(
        id='agent-1',
        user_id=USER,
        name='Agent 1',
        model_id='m',
        folder_id='f1',
        allowed_folder_ids=[],
        created_at=1,
        updated_at=1,
    )
    env.add(agent)
    await env.commit()

    await sessions.create_session(
        {
            'id': 's-old',
            'user_id': USER,
            'agent_id': 'agent-1',
            'chat_id': 'c-old',
            'created_at': 100,
            'updated_at': 100,
        },
        db=env,
    )
    await sessions.create_session(
        {
            'id': 's-new',
            'user_id': USER,
            'agent_id': 'agent-1',
            'chat_id': 'c-new',
            'created_at': 200,
            'updated_at': 200,
        },
        db=env,
    )
    await sessions.create_session(
        {'id': 's-other', 'user_id': OTHER, 'agent_id': 'agent-1', 'chat_id': 'c-other'},
        db=env,
    )

    mine = await sessions.list_for_user(USER, db=env)
    assert [item.id for item in mine] == ['s-new', 's-old']
    filtered = await sessions.list_for_user(USER, agent_id='agent-1', db=env)
    assert [item.id for item in filtered] == ['s-new', 's-old']
    assert await sessions.list_for_user(USER, agent_id='missing-agent', db=env) == []
    assert [item.id for item in await sessions.list_for_user(OTHER, db=env)] == ['s-other']

    # Cross-user update is rejected and cannot reassign user_id.
    assert await sessions.update_session('s-new', {'status': 'error', 'user_id': OTHER}, user_id=OTHER, db=env) is None
    assert await sessions.update_session('s-new', {'status': 'error'}, user_id=USER, db=env) is not None
    updated = await sessions.get_session('s-new', USER, db=env)
    assert updated.status == 'error'
    with pytest.raises(TypeError):
        await sessions.update_session('s-new', {'status': 'active'}, db=env)

    # Deleting the SubagentV2 definition must not hide historical sessions.
    assert await subagent_v2s.delete('agent-1', USER, db=env) is True
    remaining = await sessions.list_for_user(USER, agent_id='agent-1', db=env)
    assert {item.id for item in remaining} == {'s-new', 's-old'}


@pytest.mark.asyncio
async def test_subagent_v2_folder_assignment_helpers(env):
    env.add_all(
        [
            SubagentV2(
                id='agent-f1',
                user_id=USER,
                name='A1',
                model_id='m',
                folder_id='f1',
                allowed_folder_ids=['f1', 'f2', 'f3'],
                created_at=1,
                updated_at=1,
            ),
            SubagentV2(
                id='agent-f9',
                user_id=OTHER,
                name='A9',
                model_id='m',
                folder_id='f9',
                allowed_folder_ids=['f1'],
                created_at=1,
                updated_at=1,
            ),
            SubagentV2Session(
                id='sess-src',
                user_id=USER,
                agent_id='agent-f1',
                chat_id='chat-src',
                source_folder_id='f1',
                target_folder_id='f3',
                call_chain=[],
                created_at=1,
                updated_at=1,
            ),
            SubagentV2Session(
                id='sess-other',
                user_id=OTHER,
                agent_id='agent-f9',
                chat_id='chat-other',
                source_folder_id='f1',
                target_folder_id='f1',
                call_chain=[],
                created_at=1,
                updated_at=1,
            ),
        ]
    )
    await env.commit()

    assert await subagent_v2s.has_folder_assignments(USER, ['f2', 'f1']) is True
    assert await subagent_v2s.has_folder_assignments(USER, ['f2']) is False
    assert await subagent_v2s.has_folder_assignments(OTHER, ['f9']) is True
    assert await subagent_v2s.has_folder_assignments(USER, []) is False

    await subagent_v2s.clear_deleted_folder_references(USER, ['f1'], db=env)
    await subagent_v2s.clear_deleted_folder_references(USER, [], db=env)

    agent = await env.get(SubagentV2, 'agent-f1')
    assert agent.allowed_folder_ids == ['f2', 'f3']
    other_agent = await env.get(SubagentV2, 'agent-f9')
    assert other_agent.allowed_folder_ids == ['f1']

    own_session = await env.get(SubagentV2Session, 'sess-src')
    assert own_session.source_folder_id is None
    assert own_session.target_folder_id == 'f3'
    assert own_session.updated_at >= 1
    other_session = await env.get(SubagentV2Session, 'sess-other')
    assert other_session.source_folder_id == 'f1'
    assert other_session.target_folder_id == 'f1'


@pytest.mark.asyncio
async def test_real_insert_new_chat_keeps_trusted_identity(env, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def db_context(db=None):
        yield env

    monkeypatch.setattr(chats_module, 'get_async_db_context', db_context)

    async def no_permission_check(*args, **kwargs):
        return None

    monkeypatch.setattr(Chats, 'require_chat_creation_permission', no_permission_check)
    identity = TRUSTED_IDENTITY
    chat_id = 'v2-new-real'
    created = await Chats.insert_new_chat(
        chat_id,
        USER,
        ChatForm(
            folder_id='folder-trusted',
            chat={
                'id': chat_id,
                'title': 'New AI session',
                'models': ['m'],
                'history': {
                    'currentId': 'a1',
                    'messages': {
                        'u1': {
                            'id': 'u1',
                            'parentId': None,
                            'childrenIds': ['a1'],
                            'role': 'user',
                            'content': 'task',
                            'user_id': USER,
                            'meta': {'agent_v2_identity': identity, 'agent_v2_identity_verified': True},
                        },
                        'a1': {
                            'id': 'a1',
                            'parentId': 'u1',
                            'childrenIds': [],
                            'role': 'assistant',
                            'content': '',
                            'done': False,
                            'user_id': USER,
                        },
                    },
                },
            },
        ),
        internal_meta={
            'internal': True,
            'type': 'subagent',
            'agent_v2': {'subagent_id': 'agent-x', 'source_identity': identity},
        },
    )
    assert created is not None
    stored = await Chats.get_message_by_id_and_message_id(chat_id, 'u1')
    assert stored['meta']['agent_v2_identity'] == identity
    assert stored['meta']['agent_v2_identity_verified'] is True
