"""AI-only Subagent V2 session persistence, continuation, and identity tests."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import chat_messages as chat_messages_module
from open_webui.models import chats as chats_module
from open_webui.models.chat_messages import ChatMessage, ChatMessages
from open_webui.models.chats import Chat
from open_webui.models.subagent_v2 import SubagentV2, SubagentV2Session
from open_webui.utils import subagent_v2 as runtime

USER = 'user-1'


@pytest_asyncio.fixture
async def env(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Chat.__table__, ChatMessage.__table__, SubagentV2.__table__, SubagentV2Session.__table__],
        )
    session = AsyncSession(engine, expire_on_commit=False)

    @asynccontextmanager
    async def db_context(db=None):
        yield session

    monkeypatch.setattr(runtime, 'get_async_db_context', db_context)
    monkeypatch.setattr(chats_module, 'get_async_db_context', db_context)
    monkeypatch.setattr(chat_messages_module, 'get_async_db_context', db_context)

    @asynccontextmanager
    async def chat_transaction(chat_id):
        chat = await session.get(Chat, chat_id)
        yield session, chat
        await session.commit()

    monkeypatch.setattr(runtime.Chats, '_chat_transaction', chat_transaction)

    async def no_active_runs(*args, **kwargs):
        return False

    monkeypatch.setattr('open_webui.runs.has_active_runs', no_active_runs)
    monkeypatch.setattr(runtime, 'UserModel', lambda **kwargs: SimpleNamespace(**{'name': 'Test User', **kwargs}))

    now = 100
    session.add_all(
        [
            SubagentV2(
                id='agent-b',
                user_id=USER,
                name='Reviewer',
                description='review work',
                model_id='worker',
                folder_id='FB',
                allowed_folder_ids=['FA'],
                created_at=now,
                updated_at=now,
            ),
            SubagentV2(
                id='agent-other',
                user_id='user-2',
                name='Other user agent',
                description='',
                model_id='worker',
                folder_id='OTHER',
                allowed_folder_ids=['FA'],
                created_at=now,
                updated_at=now,
            ),
        ]
    )
    await session.commit()

    folders = {
        'FA': SimpleNamespace(id='FA', user_id=USER, name='Research Group', meta={'icon': '🧭'}, data={}),
        'FB': SimpleNamespace(
            id='FB', user_id=USER, name='Review Group', meta={'icon': '🔎'}, data={'system_prompt': 'Be precise'}
        ),
    }

    async def get_folder(folder_id, user_id):
        folder = folders.get(folder_id)
        return folder if folder and folder.user_id == user_id else None

    monkeypatch.setattr(runtime.Folders, 'get_folder_by_id_and_user_id', get_folder)

    source_chat = SimpleNamespace(
        id='source-chat',
        user_id=USER,
        folder_id='FA',
        title='Main work',
        chat={'models': ['lead-model']},
        meta={},
        current_message_id='source-assistant',
    )
    target_chat = SimpleNamespace(
        id='target-chat',
        user_id=USER,
        folder_id='FB',
        title='Review session',
        chat={'models': ['worker']},
        meta={
            'agent_v2': {
                'subagent_id': 'agent-b',
                'source_folder_id': 'FA',
                'source_identity': {'folder_id': 'FA', 'folder_name': 'Research Group'},
            }
        },
        current_message_id='old-assistant',
    )
    session.add(
        Chat(
            id='target-chat',
            user_id=USER,
            title='Review session',
            chat={'models': ['worker']},
            folder_id='FB',
            current_message_id='old-assistant',
            meta=target_chat.meta,
            archived=False,
            created_at=1,
            updated_at=1,
        )
    )
    await session.commit()
    await ChatMessages.upsert_message(
        'old-assistant',
        'target-chat',
        USER,
        {
            'id': 'old-assistant',
            'parentId': None,
            'childrenIds': [],
            'role': 'assistant',
            'content': 'previous answer',
            'done': True,
            'model': 'worker',
            'timestamp': 1,
        },
        db=session,
    )
    chats = {source_chat.id: source_chat, target_chat.id: target_chat}

    async def get_chat(chat_id):
        return chats.get(chat_id)

    monkeypatch.setattr(runtime.Chats, 'get_chat_by_id', get_chat)

    async def filtered(models, user):
        return models

    monkeypatch.setattr(runtime, 'get_filtered_models', filtered)

    async def emit(*args, **kwargs):
        return None

    monkeypatch.setattr(runtime, '_emit_children', emit)

    notifications = []

    async def emit_sidebar(user_id, folder_id, chat_id):
        notifications.append((user_id, folder_id, chat_id))

    monkeypatch.setattr(runtime, '_emit_sidebar_refresh', emit_sidebar)

    async def store_image(request, url, metadata, user):
        return (
            url.replace('data:image/png;base64,', 'https://stored.local/images/')
            if url.startswith('data:image/')
            else url
        )

    monkeypatch.setattr(runtime, 'store_image_url', store_image)

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(MODELS={'worker': {'id': 'worker'}}, redis=None))
    )
    yield SimpleNamespace(
        session=session,
        request=request,
        notifications=notifications,
        source_chat=source_chat,
        target_chat=target_chat,
        chats=chats,
    )
    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_new_session_is_saved_with_source_identity_and_target_folder(env, monkeypatch):
    captured = {}
    turns_seen = []

    async def insert_new_chat(chat_id, user_id, form, **kwargs):
        captured['chat_id'] = chat_id
        captured['form'] = form
        captured['meta'] = kwargs.get('internal_meta')
        return SimpleNamespace(id=chat_id, meta=kwargs.get('internal_meta') or {})

    monkeypatch.setattr(runtime.Chats, 'insert_new_chat', insert_new_chat)

    async def execute(request, user, agent, turn, parent_metadata):
        turns_seen.append(turn)
        return {
            'status': 'completed',
            'summary': 'review complete',
            'error': None,
            'session_id': turn['session_id'],
            'chat_id': turn['chat_id'],
        }

    monkeypatch.setattr(runtime, '_execute_turn', execute)
    result = await runtime.communicate(
        env.request,
        {'id': USER, 'role': 'user'},
        'source-chat',
        'agent-b',
        'Inspect this',
        context='important context',
        title='Review task',
        metadata={'model_id': 'lead-model'},
        image_urls=['/api/v1/files/source-img/content'],
    )

    assert 'review complete' in result
    image_parts = turns_seen[0]['history'][0]['content']
    assert isinstance(image_parts, list)
    assert '/api/v1/files/source-img/content' in image_parts[0]['text']
    assert image_parts[1]['image_url']['url'] == '/api/v1/files/source-img/content'
    assert captured['form'].folder_id == 'FB'
    assert captured['form'].chat['models'] == ['worker']
    assert 'Research Group' in captured['form'].chat['params']['system']
    assert 'not to a human user' in captured['form'].chat['params']['system']
    user_message = captured['form'].chat['history']['messages'][
        next(iter(captured['form'].chat['history']['messages']))
    ]
    stored_file = user_message['files'][0]
    assert stored_file['url'] == 'source-img'
    assert stored_file['content_type'] == 'image/png'
    file_url = (
        stored_file['url']
        if stored_file['url'].startswith(('data', 'http'))
        else f'https://webui.test/api/v1/files/{stored_file["url"]}'
        + ('/content' if stored_file.get('content_type') else '')
    )
    assert file_url == 'https://webui.test/api/v1/files/source-img/content'
    assert user_message['meta']['agent_v2_identity']['folder_name'] == 'Research Group'
    assert user_message['meta']['agent_v2_identity']['icon'] == '🧭'
    assert captured['meta']['agent_v2']['source_folder_id'] == 'FA'
    assert captured['meta']['parent_message_id'] == 'source-assistant'
    assert captured['meta']['agent_v2']['features'] == {
        'web_search': False,
        'image_generation': False,
        'video_generation': False,
        'code_interpreter': False,
    }

    row = (await env.session.execute(select(SubagentV2Session))).scalar_one()
    assert row.user_id == USER
    assert row.source_folder_id == 'FA'
    assert row.target_folder_id == 'FB'
    assert row.chat_id == captured['chat_id']
    assert row.status == 'running'
    assert ('user-1', 'FB', captured['chat_id']) in env.notifications
    assert ('user-1', 'FA', captured['chat_id']) in env.notifications


@pytest.mark.asyncio
async def test_ai_lists_only_matching_source_group_sessions_and_can_continue(env, monkeypatch):
    session = SubagentV2Session(
        id='session-1',
        user_id=USER,
        agent_id='agent-b',
        agent_name='Reviewer',
        chat_id='target-chat',
        source_folder_id='FA',
        source_folder_name='Research Group',
        source_chat_id='source-chat',
        target_folder_id='FB',
        call_chain=['group:FA'],
        status='completed',
        created_at=1,
        updated_at=2,
    )
    env.session.add(session)
    # Same target but a different source group must not appear.
    env.session.add(
        SubagentV2Session(
            id='session-fb',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='other-target',
            source_folder_id='FB',
            source_folder_name='Review Group',
            source_chat_id='other-source',
            target_folder_id='FB',
            call_chain=[],
            status='completed',
            created_at=1,
            updated_at=1,
        )
    )
    await env.session.commit()

    listed = await runtime.list_sessions_for_ai(env.request, {'id': USER}, 'source-chat', 'agent-b')
    assert [item['session_id'] for item in listed['sessions']] == ['session-1']
    assert listed['sessions'][0]['can_continue'] is True

    seen_turns = []

    async def execute(request, user, agent, turn, parent_metadata):
        seen_turns.append(turn)
        return {
            'status': 'completed',
            'summary': 'follow-up done',
            'error': None,
            'session_id': turn['session_id'],
            'chat_id': turn['chat_id'],
        }

    monkeypatch.setattr(runtime, '_execute_turn', execute)
    result = await runtime.communicate(
        env.request,
        {'id': USER},
        'source-chat',
        'agent-b',
        'Please expand',
        session_id='session-1',
        metadata={'model_id': 'lead-model'},
    )
    assert 'follow-up done' in result
    assert seen_turns[0]['chat_id'] == 'target-chat'
    assert seen_turns[0]['history'][-1] == {'role': 'user', 'content': 'Please expand'}
    messages = await ChatMessages.get_messages_map_by_chat_id('target-chat', db=env.session)
    new_users = [m for m in messages.values() if m.get('content') == 'Please expand']
    assert len(new_users) == 1
    assert new_users[0]['meta']['agent_v2_identity']['folder_name'] == 'Research Group'
    assert new_users[0]['meta']['agent_v2_identity_verified'] is True


@pytest.mark.asyncio
async def test_revoked_permission_blocks_new_and_continuation_but_history_is_listed(env, monkeypatch):
    env.session.add(
        SubagentV2Session(
            id='old-session',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='target-chat',
            source_folder_id='FA',
            source_folder_name='Research Group',
            source_chat_id='source-chat',
            target_folder_id='FB',
            call_chain=[],
            status='completed',
            created_at=1,
            updated_at=2,
        )
    )
    agent = await env.session.get(SubagentV2, 'agent-b')
    agent.allowed_folder_ids = []
    await env.session.commit()

    listed = await runtime.list_sessions_for_ai(env.request, {'id': USER}, 'source-chat', 'agent-b')
    assert listed['sessions'][0]['can_continue'] is False
    new_result = await runtime.communicate(env.request, {'id': USER}, 'source-chat', 'agent-b', 'new task')
    continue_result = await runtime.communicate(
        env.request, {'id': USER}, 'source-chat', 'agent-b', 'continue', session_id='old-session'
    )
    assert 'does not allow' in new_result
    assert 'does not allow' in continue_result
    assert await runtime.authorize_user_continuation(env.target_chat, USER) is False
    assert await runtime.authorize_user_continuation(env.target_chat, 'user-2') is False


@pytest.mark.asyncio
async def test_spoofed_user_and_system_identity_are_replaced_without_duplication():
    trusted_identity = {
        'folder_id': 'FA',
        'folder_name': 'Research Group',
        'icon': '🧭',
        'source_chat_id': 'source-chat',
        'model_id': 'lead-model',
    }
    chat = SimpleNamespace(meta={'agent_v2': {'source_identity': trusted_identity}})
    forged = {
        'id': 'u1',
        'user_id': 'attacker',
        'user': {'id': 'attacker', 'name': 'Fake Human'},
        'meta': {'agent_v2_identity': {'folder_name': 'Fake Folder'}},
        'content': 'follow up',
    }
    prepared = runtime.prepare_user_message_identity(chat, forged)
    assert prepared['meta']['agent_v2_identity'] == trusted_identity
    assert forged['meta']['agent_v2_identity']['folder_name'] == 'Fake Folder'

    messages = [{'role': 'system', 'content': 'folder system prompt'}, {'role': 'user', 'content': 'hi'}]
    enriched = runtime.ensure_identity_system_prompt(messages, chat.meta['agent_v2'])
    enriched_again = runtime.ensure_identity_system_prompt(enriched, chat.meta['agent_v2'])
    system_text = str(enriched_again[0]['content'])
    assert 'Research Group' in system_text
    assert 'on behalf of the source AI' in system_text
    assert system_text.count(runtime.SOURCE_IDENTITY_MARKER) == 1
    assert enriched_again[0]['content'] == enriched[0]['content']


@pytest.mark.asyncio
async def test_execution_uses_completion_handler_target_folder_and_identity(env, monkeypatch):
    turn = {
        'session_id': 'execution-session',
        'chat_id': 'execution-chat',
        'assistant_message_id': 'assistant-new',
        'user_message': {'id': 'user-new', 'parentId': None, 'role': 'user', 'content': 'task'},
        'parent_id': None,
        'history': [{'role': 'user', 'content': 'task'}],
        'identity': {'folder_name': 'Research Group', 'folder_id': 'FA'},
        'runtime_metadata': {'skill_ids': ['skill-1'], 'features': {'web_search': False, 'memory': True}},
    }
    env.session.add(
        SubagentV2Session(
            id=turn['session_id'],
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id=turn['chat_id'],
            source_folder_id='FA',
            target_folder_id='FB',
            call_chain=[],
            status='running',
            created_at=1,
            updated_at=1,
        )
    )
    await env.session.commit()

    handler_payload = {}

    child_state = {}

    async def build_request(app, user_id, internal):
        state = SimpleNamespace()
        child_state['state'] = state
        return SimpleNamespace(state=state, app=app, user_id=user_id, internal=internal)

    async def handler(child_request, form_data, user):
        handler_payload.update(form_data)
        handler_payload['_request_internal'] = child_request.internal

    async def get_message(chat_id, message_id):
        return {'id': message_id, 'role': 'assistant', 'content': 'final answer', 'done': True}

    async def upsert(*args, **kwargs):
        return None

    monkeypatch.setattr(runtime, '_build_request', build_request)
    monkeypatch.setattr(runtime.Chats, 'get_message_by_id_and_message_id', get_message)
    monkeypatch.setattr(runtime.Chats, 'upsert_message_to_chat_by_id_and_message_id', upsert)
    env.request.app.state.CHAT_COMPLETION_HANDLER = handler

    agent = await env.session.get(SubagentV2, 'agent-b')
    agent.web_search_enabled = True
    agent.image_generation_enabled = True
    agent.video_generation_enabled = True
    agent.code_interpreter_enabled = True
    result = await runtime._execute_turn(
        env.request,
        SimpleNamespace(id=USER, name='Test User'),
        agent,
        turn,
        {},
    )
    assert result['status'] == 'completed'
    assert result['summary'] == 'final answer'
    assert handler_payload['folder_id'] == 'FB'
    assert handler_payload['model'] == 'worker'
    assert handler_payload['chat_id'] == 'execution-chat'
    assert 'Research Group' in handler_payload['params']['system']
    assert handler_payload['_request_internal'] is True
    assert handler_payload['skill_ids'] == ['skill-1']
    assert handler_payload['features']['web_search'] is True
    assert handler_payload['features']['image_generation'] is True
    assert handler_payload['features']['video_generation'] is True
    assert handler_payload['features']['code_interpreter'] is True
    assert handler_payload['features']['memory'] is True
    assert child_state['state'].subagent_v2_features['web_search'] is True
    stored = await env.session.get(SubagentV2Session, turn['session_id'])
    assert stored.status == 'completed'
    assert (USER, 'FB', turn['chat_id']) in env.notifications


@pytest.mark.asyncio
async def test_database_internal_flag_cannot_bypass_authorization(env, monkeypatch):
    from fastapi import HTTPException

    async def deny(*args, **kwargs):
        return False

    monkeypatch.setattr(runtime, 'authorize_user_continuation', deny)
    chat = SimpleNamespace(id='chat-1', user_id=USER, meta={'agent_v2': {'source_folder_id': 'FA'}})
    replay = {'id': 'existing-internal', 'content': 'different content', 'meta': {'internal': True}}
    with pytest.raises(HTTPException) as error:
        await runtime.prepare_chat_turn_user_message(chat, replay, server_internal=False, user_id=USER)
    assert error.value.status_code == 403

    server_ok = await runtime.prepare_chat_turn_user_message(chat, replay, server_internal=True, user_id=USER)
    assert server_ok['meta']['internal'] is True

    normal = SimpleNamespace(id='normal', user_id=USER, meta={})
    spoof = {
        'meta': {
            'internal': True,
            'agent_v2_identity': {'folder_id': 'x', 'folder_name': 'Fake admin'},
            'agent_v2_identity_verified': True,
        }
    }
    cleaned = await runtime.prepare_chat_turn_user_message(normal, spoof, server_internal=False)
    assert 'agent_v2_identity' not in cleaned['meta']
    assert 'agent_v2_identity_verified' not in cleaned['meta']
    assert 'internal' not in cleaned['meta']


@pytest.mark.asyncio
async def test_background_continuation_registers_run_under_child_chat_id(env, monkeypatch):
    env.session.add(
        SubagentV2Session(
            id='background-session',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='target-chat',
            source_folder_id='FA',
            source_folder_name='Research Group',
            source_chat_id='source-chat',
            target_folder_id='FB',
            call_chain=[],
            status='completed',
            created_at=1,
            updated_at=2,
        )
    )
    await env.session.commit()

    captured = {}

    async def fake_create_run(redis, coro, id, run_id):
        captured.update(id=id, run_id=run_id)
        coro.close()
        return run_id, None

    monkeypatch.setattr(runtime, 'create_run', fake_create_run)
    result = json.loads(
        await runtime.communicate(
            env.request,
            {'id': USER},
            'source-chat',
            'agent-b',
            'continue in background',
            session_id='background-session',
            background=True,
        )
    )
    assert result['status'] == 'dispatched'
    assert result['subagent_chat_id'] == 'target-chat'
    assert captured['id'] == 'target-chat'
    assert captured['id'] != 'background-session'


@pytest.mark.asyncio
async def test_pending_tool_approval_returns_waiting_without_corrupting_message(env, monkeypatch):
    turn = {
        'session_id': 'waiting-session',
        'chat_id': 'waiting-chat',
        'assistant_message_id': 'waiting-assistant',
        'user_message': {'id': 'waiting-user', 'parentId': None},
        'history': [{'role': 'user', 'content': 'run tool'}],
        'identity': {'folder_name': 'Research Group'},
        'runtime_metadata': {},
    }
    env.session.add(
        SubagentV2Session(
            id=turn['session_id'],
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id=turn['chat_id'],
            source_folder_id='FA',
            target_folder_id='FB',
            call_chain=[],
            status='running',
            created_at=1,
            updated_at=1,
        )
    )
    await env.session.commit()

    async def build_request(*args, **kwargs):
        return SimpleNamespace(state=SimpleNamespace())

    async def handler(*args, **kwargs):
        return None

    async def get_message(chat_id, message_id):
        return {
            'id': message_id,
            'done': False,
            'content': 'approval needed',
            'output': [{'type': 'function_call', 'call_id': 'call-1', 'status': 'requires_approval'}],
        }

    async def unexpected_upsert(*args, **kwargs):
        raise AssertionError('A waiting approval message must not be marked failed or done.')

    monkeypatch.setattr(runtime, '_build_request', build_request)
    monkeypatch.setattr(runtime.Chats, 'get_message_by_id_and_message_id', get_message)
    monkeypatch.setattr(runtime.Chats, 'upsert_message_to_chat_by_id_and_message_id', unexpected_upsert)
    env.request.app.state.CHAT_COMPLETION_HANDLER = handler
    result = await runtime._execute_turn(
        env.request,
        SimpleNamespace(id=USER, name='Test User'),
        await env.session.get(SubagentV2, 'agent-b'),
        turn,
        {},
    )
    assert result['status'] == 'waiting'
    stored = await env.session.get(SubagentV2Session, turn['session_id'])
    assert stored.status == 'waiting'


@pytest.mark.asyncio
async def test_continuation_uses_current_agent_model_and_syncs_chain(env, monkeypatch):
    agent = await env.session.get(SubagentV2, 'agent-b')
    agent.model_id = 'worker-v2'
    env.request.app.state.MODELS['worker-v2'] = {'id': 'worker-v2'}
    env.session.add(
        SubagentV2Session(
            id='model-session',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='target-chat',
            source_folder_id='FA',
            source_folder_name='Research Group',
            source_chat_id='source-chat',
            target_folder_id='FB',
            call_chain=[],
            status='completed',
            created_at=1,
            updated_at=2,
        )
    )
    await env.session.commit()
    captured = {}

    async def get_map(chat_id):
        return {'old-assistant': {'id': 'old-assistant', 'parentId': None, 'role': 'assistant', 'content': 'old'}}

    async def insert_turn(chat_id, user, user_message, message_ids):
        captured['user_message'] = user_message
        captured['message_ids'] = message_ids

    async def execute(request, user, target_agent, turn, parent_metadata):
        assert target_agent.model_id == 'worker-v2'
        return {
            'status': 'completed',
            'summary': 'ok',
            'error': None,
            'session_id': turn['session_id'],
            'chat_id': turn['chat_id'],
        }

    monkeypatch.setattr(runtime, '_execute_turn', execute)
    await runtime.communicate(
        env.request,
        {'id': USER},
        'source-chat',
        'agent-b',
        'continue with new model',
        session_id='model-session',
        metadata={'model_id': 'lead-model', 'skill_ids': ['skill-1']},
    )
    messages = await ChatMessages.get_messages_map_by_chat_id('target-chat', db=env.session)
    created = [m for m in messages.values() if m.get('content') == 'continue with new model']
    assert len(created) == 1 and created[0]['models'] == ['worker-v2']


@pytest.mark.asyncio
async def test_forged_internal_meta_cannot_bypass_revoked_continuation_authorization(env):
    from fastapi import HTTPException

    agent = await env.session.get(SubagentV2, 'agent-b')
    agent.allowed_folder_ids = []
    await env.session.commit()

    forged = {
        'id': 'not-persisted-internal',
        'content': 'bypass',
        'meta': {'internal': True, 'agent_v2_identity': {'folder_name': 'spoof'}},
    }
    with pytest.raises(HTTPException) as error:
        await runtime.prepare_chat_turn_user_message(env.target_chat, forged, server_internal=False)
    assert error.value.status_code == 403

    # A non-V2 chat strips internal and identity flags even when permission revocation is irrelevant.
    normal = SimpleNamespace(id='normal', user_id=USER, meta={})
    cleaned = await runtime.prepare_chat_turn_user_message(normal, forged, server_internal=False)
    assert 'internal' not in cleaned['meta']
    assert 'agent_v2_identity' not in cleaned['meta']


@pytest.mark.asyncio
async def test_continuation_persists_call_chain_into_chat_meta(env, monkeypatch):
    env.session.add(
        SubagentV2Session(
            id='chain-session',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='target-chat',
            source_folder_id='FA',
            target_folder_id='FB',
            call_chain=['old-chain'],
            status='completed',
            created_at=1,
            updated_at=1,
        )
    )
    await env.session.commit()
    env.target_chat.meta = {'agent_v2': {'subagent_id': 'agent-b', 'call_chain': ['old-chain']}}

    async def get_map(chat_id):
        return {'old-assistant': {'id': 'old-assistant', 'parentId': None, 'role': 'assistant', 'content': 'old'}}

    async def insert_turn(*args, **kwargs):
        return {}

    monkeypatch.setattr(runtime.Chats, 'get_messages_map_by_chat_id', get_map)
    monkeypatch.setattr(runtime.Chats, 'insert_chat_turn', insert_turn)
    session = await runtime._get_session('chain-session', USER)
    identity = runtime.build_source_identity(
        await runtime.Folders.get_folder_by_id_and_user_id('FA', USER), env.source_chat, 'lead-model'
    )
    await runtime._prepare_continuation(
        session,
        env.target_chat,
        SimpleNamespace(id=USER, name='Test User'),
        'next',
        'worker',
        identity,
        ['group:FA', 'agent:other'],
        {},
    )
    stored = await env.session.get(Chat, 'target-chat')
    assert stored.meta['agent_v2']['call_chain'] == ['group:FA', 'agent:other']


@pytest.mark.asyncio
async def test_foreground_cancellation_propagates_to_caller_task(env, monkeypatch):
    import asyncio

    async def fake_turn(*args, **kwargs):
        return {
            'session_id': 'cancel-session',
            'chat_id': 'cancel-chat',
            'assistant_message_id': 'cancel-assistant',
            'user_message': {'id': 'cancel-user', 'parentId': None},
            'history': [{'role': 'user', 'content': 'long task'}],
            'identity': {'folder_name': 'Research Group'},
            'runtime_metadata': {},
        }

    async def slow_execute(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(runtime, '_create_new_child_ids', fake_turn)
    monkeypatch.setattr(runtime, '_execute_turn', slow_execute)
    task = asyncio.create_task(
        runtime.communicate(env.request, {'id': USER}, 'source-chat', 'agent-b', 'long task', background=False)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled() is True


@pytest.mark.asyncio
async def test_transaction_blocks_second_continuation_while_placeholder_unfinished(env):
    env.session.add(
        SubagentV2Session(
            id='busy-session',
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id='target-chat',
            source_folder_id='FA',
            source_folder_name='Research Group',
            source_chat_id='source-chat',
            target_folder_id='FB',
            call_chain=[],
            status='completed',
            created_at=1,
            updated_at=2,
        )
    )
    await env.session.commit()
    session = await runtime._get_session('busy-session', USER)
    identity = {'folder_id': 'FA', 'folder_name': 'Research Group'}
    user = SimpleNamespace(id=USER, name='Test User')
    turn = await runtime._prepare_continuation(
        session, env.target_chat, user, 'first', 'worker', identity, ['group:FA'], {}
    )
    assert turn['history'][-1]['content'] == 'first'
    with pytest.raises(ValueError, match='already running'):
        await runtime._prepare_continuation(
            session, env.target_chat, user, 'second', 'worker', identity, ['group:FA'], {}
        )
    messages = await ChatMessages.get_messages_map_by_chat_id('target-chat', db=env.session)
    assert [m for m in messages.values() if m.get('content') == 'second'] == []


def test_model_capability_and_builtin_tool_overrides_are_shallow_and_do_not_mutate_global_model():
    model = {
        'id': 'm',
        'info': {'meta': {'capabilities': {'builtin_tools': True}, 'builtinTools': {}}},
    }
    enabled = {
        'web_search': True,
        'image_generation': True,
        'video_generation': True,
        'code_interpreter': True,
    }
    overridden = runtime.model_with_agent_feature_overrides(model, enabled)
    for key in enabled:
        assert overridden['info']['meta']['capabilities'][key] is True
        assert overridden['info']['meta']['builtinTools'][key] is True
        assert overridden['info']['meta']['capabilities']['builtin_tools'] is True
    assert 'web_search' not in model['info']['meta']['capabilities']
    assert 'web_search' not in model['info']['meta']['builtinTools']

    disabled = runtime.model_with_agent_feature_overrides(overridden, {key: False for key in enabled})
    for key in enabled:
        assert disabled['info']['meta']['capabilities'][key] is False
        assert disabled['info']['meta']['builtinTools'][key] is False


def test_pyodide_internal_payload_omits_synthetic_session_id():
    internal = runtime.build_pyodide_event_data(
        'print(1)', {'internal': True, 'session_id': 'agent-v2:chat', 'files': [{'id': 'f1'}]}, call_id='c1'
    )
    assert internal['type'] == 'execute:python'
    assert internal['data'] == {'id': 'c1', 'code': 'print(1)', 'files': [{'id': 'f1'}]}
    payload = runtime.event_data_for_session(internal, 'real-socket-session')
    assert payload['data']['session_id'] == 'real-socket-session'
    assert 'session_id' not in internal['data']  # can_resume stays True in get_event_call

    normal = runtime.build_pyodide_event_data(
        'print(1)', {'internal': False, 'session_id': 'browser-session'}, call_id='c2'
    )
    assert normal['data']['session_id'] == 'browser-session'


@pytest.mark.asyncio
async def test_chat_feature_lookup_uses_latest_subagent_definition(env):
    agent = await env.session.get(SubagentV2, 'agent-b')
    agent.web_search_enabled = True
    agent.code_interpreter_enabled = True
    await env.session.commit()
    features = await runtime.get_agent_features_for_chat(
        {'agent_v2': {'subagent_id': 'agent-b', 'features': {'web_search': False}}}, USER
    )
    assert features == {
        'web_search': True,
        'image_generation': False,
        'video_generation': False,
        'code_interpreter': True,
    }


def test_collects_subagent_result_images_from_files_and_output():
    message = {
        'content': 'Done',
        'files': [{'type': 'image', 'url': '/api/v1/files/out-1/content'}],
        'output': [
            {'type': 'message', 'content': [{'type': 'output_text', 'text': 'Done'}]},
            {
                'type': 'function_call_output',
                'files': [{'type': 'image', 'url': '/api/v1/files/out-2/content'}],
                'output': [{'type': 'input_image', 'image_url': '/api/v1/files/out-3/content'}],
            },
        ],
    }
    urls = runtime._collect_message_image_urls(message)
    assert urls == [
        '/api/v1/files/out-1/content',
        '/api/v1/files/out-2/content',
        '/api/v1/files/out-3/content',
    ]


@pytest.mark.asyncio
async def test_returned_images_are_renderable_markdown_for_source_ai(env, monkeypatch):
    turn = {
        'session_id': 'img-out-session',
        'chat_id': 'img-out-chat',
        'assistant_message_id': 'img-out-assistant',
        'user_message': {'id': 'u', 'parentId': None},
        'history': [{'role': 'user', 'content': 'make image'}],
        'identity': {'folder_name': 'Research Group'},
        'runtime_metadata': {},
    }
    env.session.add(
        SubagentV2Session(
            id=turn['session_id'],
            user_id=USER,
            agent_id='agent-b',
            agent_name='Reviewer',
            chat_id=turn['chat_id'],
            source_folder_id='FA',
            target_folder_id='FB',
            call_chain=[],
            status='running',
            created_at=1,
            updated_at=1,
        )
    )
    await env.session.commit()

    async def build_request(*args, **kwargs):
        return SimpleNamespace(state=SimpleNamespace())

    async def handler(*args, **kwargs):
        return None

    async def get_message(*args, **kwargs):
        return {
            'id': turn['assistant_message_id'],
            'content': 'The image is ready.',
            'done': True,
            'files': [{'type': 'image', 'url': '/api/v1/files/result-1/content'}],
        }

    monkeypatch.setattr(runtime, '_build_request', build_request)
    monkeypatch.setattr(runtime.Chats, 'get_message_by_id_and_message_id', get_message)
    env.request.app.state.CHAT_COMPLETION_HANDLER = handler
    result = await runtime._execute_turn(
        env.request,
        SimpleNamespace(id=USER, name='Test User'),
        await env.session.get(SubagentV2, 'agent-b'),
        turn,
        {},
    )
    assert result['images'] == ['/api/v1/files/result-1/content']
    text = runtime._format_result(result)
    assert '![Subagent image 1](/api/v1/files/result-1/content)' in text
    assert 'final answer' in text


@pytest.mark.asyncio
async def test_resolve_file_ids_attached_and_owned_and_rejects_foreign_file(env, monkeypatch):
    from open_webui.models.files import Files

    async def get_map(chat_id):
        return {'m': {'files': [{'id': 'attached-1', 'type': 'image', 'url': '/api/v1/files/attached-1/content'}]}}

    monkeypatch.setattr(runtime.Chats, 'get_messages_map_by_chat_id', get_map)
    attached = await runtime.resolve_input_files(
        env.request, SimpleNamespace(id=USER), 'source-chat', {}, ['attached-1'], None
    )
    assert attached[0]['id'] == 'attached-1'

    async def foreign_file(file_id):
        return SimpleNamespace(user_id='someone-else', meta={'content_type': 'image/png'})

    monkeypatch.setattr(Files, 'get_file_by_id', foreign_file)
    with pytest.raises(ValueError, match='not attached'):
        await runtime.resolve_input_files(
            env.request, SimpleNamespace(id=USER), 'source-chat', {}, ['foreign-file'], None
        )


@pytest.mark.asyncio
async def test_resolve_file_ids_match_exact_id_not_prefix(env, monkeypatch):
    async def get_map(chat_id):
        return {
            'm': {
                'files': [
                    {'id': 'img-10', 'type': 'image', 'url': '/api/v1/files/img-10/content'},
                    {'id': 'img-1', 'type': 'image', 'url': '/api/v1/files/img-1/content'},
                ]
            }
        }

    monkeypatch.setattr(runtime.Chats, 'get_messages_map_by_chat_id', get_map)
    resolved = await runtime.resolve_input_files(
        env.request, SimpleNamespace(id=USER), 'source-chat', {}, ['img-1'], None
    )
    assert [entry['id'] for entry in resolved] == ['img-1']


def test_image_url_hint_lists_non_data_image_urls_once():
    files = [
        {'type': 'image', 'url': '/api/v1/files/a/content'},
        {'type': 'image', 'url': 'data:image/png;base64,AAAA'},
        {'type': 'file', 'url': '/api/v1/files/doc/content'},
        {'type': 'image_url', 'image_url': {'url': '/api/v1/files/b/content'}},
        {'type': 'image', 'url': '/api/v1/files/a/content'},
    ]
    hint = runtime.image_url_hint(files)
    assert '/api/v1/files/a/content' in hint
    assert '/api/v1/files/b/content' in hint
    assert 'data:image' not in hint
    assert '/api/v1/files/doc/content' not in hint
    assert hint.count('/api/v1/files/a/content') == 1
    assert runtime._is_image_entry({'type': 'input_image', 'image_url': '/api/v1/files/c/content'})
    assert not runtime._is_image_entry({'type': 'file', 'url': '/api/v1/files/doc/content'})


def test_user_content_for_model_handles_list_content_and_hint():
    content = runtime._user_content_for_model(
        [
            {'type': 'text', 'text': 'look'},
            {'type': 'image_url', 'image_url': {'url': '/api/v1/files/old/content'}},
        ],
        [{'type': 'image', 'url': '/api/v1/files/new/content'}],
    )
    assert isinstance(content, list)
    assert content[0]['type'] == 'text'
    assert 'look' in content[0]['text']
    assert '/api/v1/files/new/content' in content[0]['text']
    assert content[1] == {'type': 'image_url', 'image_url': {'url': '/api/v1/files/new/content'}}


def test_build_source_identity_prefers_assistant_avatar_and_falls_back_to_icon():
    source_chat = SimpleNamespace(id='source-chat', chat={'models': ['lead-model']})
    folder = SimpleNamespace(
        id='FA',
        name='沈书意',
        meta={'icon': '🧭', 'avatar_url': '/api/v1/files/avatar/content'},
    )

    identity = runtime.build_source_identity(folder, source_chat)
    assert identity['profile_image_url'] == '/api/v1/files/avatar/content'
    assert identity['icon'] == '🧭'

    folder.meta = {'icon': 'https://example.com/folder-icon.png'}
    assert (
        runtime.build_source_identity(folder, source_chat)['profile_image_url']
        == 'https://example.com/folder-icon.png'
    )


def test_display_and_model_file_urls_match_frontend_rules():
    for raw_url in (
        '/api/v1/files/file-12345678/content',
        '/api/v1/files/file-12345678',
        'https://cdn.example.com/a.png',
    ):
        entry = runtime._to_display_file_entry({'type': 'image', 'url': raw_url})
        assert entry['content_type']
        file_url = (
            entry['url']
            if entry['url'].startswith(('data', 'http'))
            else f'https://host.test/api/v1/files/{entry["url"]}' + ('/content' if entry.get('content_type') else '')
        )
        assert '/files//api/' not in file_url
        model_url = runtime._download_url_for_entry(entry)
        assert model_url.endswith('/content') or model_url.startswith('https://cdn.example.com/')

    # Plain file ID stored on a normal user attachment is also expanded for the model.
    plain_id = runtime._to_display_file_entry(
        {'type': 'image', 'url': 'plain-file-id-1234', 'content_type': 'image/webp'}
    )
    assert plain_id['url'] == 'plain-file-id-1234'
    assert runtime._download_url_for_entry(plain_id) == '/api/v1/files/plain-file-id-1234/content'
