"""Folder projection of persisted Subagent V2 chats and their counts."""

from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import chat_messages as chat_messages_module
from open_webui.models import chats as chats_module
from open_webui.models.chat_messages import ChatMessage, ChatMessages
from open_webui.models.chats import Chat, Chats
from open_webui.models.subagent_v2 import SubagentV2, SubagentV2Session
from open_webui.utils import subagent_v2 as runtime

USER = 'user-1'


@pytest_asyncio.fixture
async def db(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Chat.__table__, ChatMessage.__table__, SubagentV2.__table__, SubagentV2Session.__table__],
        )
    session = AsyncSession(engine, expire_on_commit=False)

    @asynccontextmanager
    async def context(db=None):
        yield session

    monkeypatch.setattr(chats_module, 'get_async_db_context', context)
    monkeypatch.setattr(chat_messages_module, 'get_async_db_context', context)

    async def no_tags(*args, **kwargs):
        return {}

    monkeypatch.setattr(chats_module.Tags, 'get_tags_by_resources', no_tags)
    monkeypatch.setattr(runtime, 'get_async_db_context', context)

    session.add_all(
        [
            Chat(
                id='normal-fa',
                user_id=USER,
                title='Normal FA',
                chat={},
                folder_id='FA',
                meta={},
                archived=False,
                created_at=1,
                updated_at=10,
            ),
            Chat(
                id='shared-child',
                user_id=USER,
                title='Internal child saved in FB',
                chat={},
                folder_id='FB',
                meta={
                    'internal': True,
                    'type': 'subagent',
                    'agent_v2': {'source_folder_id': 'FA', 'subagent_id': 'B'},
                },
                archived=False,
                created_at=2,
                updated_at=20,
            ),
            Chat(
                id='foreign-chat',
                user_id='other-user',
                title='Other user',
                chat={},
                folder_id='FB',
                meta={},
                archived=False,
                created_at=3,
                updated_at=30,
            ),
            SubagentV2(
                id='A',
                user_id=USER,
                name='A',
                description='',
                model_id='m',
                folder_id='FA',
                allowed_folder_ids=[],
                created_at=1,
                updated_at=1,
            ),
            SubagentV2(
                id='B',
                user_id=USER,
                name='B',
                description='',
                model_id='m',
                folder_id='FB',
                allowed_folder_ids=['FA'],
                created_at=1,
                updated_at=1,
            ),
            SubagentV2Session(
                id='s1',
                user_id=USER,
                agent_id='B',
                agent_name='B',
                chat_id='shared-child',
                source_folder_id='FA',
                source_folder_name='FA',
                source_chat_id='main-a',
                target_folder_id='FB',
                call_chain=[],
                status='completed',
                created_at=2,
                updated_at=2,
            ),
        ]
    )
    await session.commit()
    await ChatMessages.upsert_message(
        'shared-assistant',
        'shared-child',
        USER,
        {
            'id': 'shared-assistant',
            'parentId': None,
            'childrenIds': [],
            'role': 'assistant',
            'content': 'result',
            'done': True,
            'timestamp': 2,
        },
        db=session,
    )
    yield session
    await session.close()
    await engine.dispose()


async def ids(folder_id):
    rows = await Chats.get_chats_by_folder_id_and_user_id(folder_id, USER, skip=0, limit=60)
    return {row.id for row in rows}


@pytest.mark.asyncio
async def test_target_folder_always_sees_saved_chat_and_source_only_when_mutual(db):
    assert await ids('FB') == {'shared-child'}
    assert await ids('FA') == {'normal-fa'}

    assert await Chats.count_chats_by_folder_ids_and_user_id(['FB'], USER) == 1
    assert await Chats.count_chats_by_folder_ids_and_user_id(['FA'], USER) == 1

    a = await db.get(SubagentV2, 'A')
    a.allowed_folder_ids = ['FB']
    await db.commit()

    assert await ids('FA') == {'normal-fa', 'shared-child'}
    assert await ids('FB') == {'shared-child'}
    assert await Chats.count_chats_by_folder_ids_and_user_id(['FA'], USER) == 2

    a.allowed_folder_ids = []
    await db.commit()
    assert await ids('FA') == {'normal-fa'}


@pytest.mark.asyncio
async def test_projection_respects_current_chat_folder_and_archive_count(db):
    a = await db.get(SubagentV2, 'A')
    a.allowed_folder_ids = ['FB']
    shared = await db.get(Chat, 'shared-child')
    shared.archived = True
    await db.commit()
    assert await ids('FB') == set()
    assert await Chats.count_chats_by_folder_ids_and_user_id(['FB'], USER) == 0

    shared.archived = False
    shared.folder_id = 'FC'
    await db.commit()
    assert await ids('FB') == set()
    assert await Chats.count_chats_by_folder_ids_and_user_id(['FB'], USER) == 0


@pytest.mark.asyncio
async def test_strict_delete_count_unread_sets_and_sql_subquery_consistency(db):
    # Display visibility can include shared chats; delete checks count only physical Folder chats.
    a = await db.get(SubagentV2, 'A')
    a.allowed_folder_ids = ['FB']
    await db.commit()

    assert await ids('FA') == {'normal-fa', 'shared-child'}
    assert await Chats.count_chats_for_folder_deletion(['FA'], USER, include_archived=True) == 1
    assert await Chats.count_chats_for_folder_deletion(['FB'], USER, include_archived=True) == 1
    assert await Chats.count_chats_for_folder_deletion(['FB'], USER, include_archived=False) == 1

    # A message is considered unread only if last_read_at is older; set last_read_at=0 and ensure it qualifies.
    fa_sets = await Chats.get_unread_chat_ids_by_folder_ids(
        USER,
        ['FA'],
    )
    assert 'normal-fa' in fa_sets['FA']
    # Cross-Folder shared chat also appears in source Folder's list and therefore its unread set.
    assert 'shared-child' in fa_sets['FA']
    fb_sets = await Chats.get_unread_chat_ids_by_folder_ids(USER, ['FB'])
    assert 'shared-child' in fb_sets['FB']


@pytest.mark.asyncio
async def test_sidebar_shared_folder_endpoints_return_v2_sessions_and_consistent_totals(db):
    a = await db.get(SubagentV2, 'A')
    a.allowed_folder_ids = ['FB']
    await db.commit()

    # Non-workspace sidebar mode: getSharedFolderChats calls these two methods.
    fb_rows = await Chats.get_all_chats_by_folder_id('FB', skip=0, limit=10, user_id=USER)
    assert {row['id'] for row in fb_rows} == {'foreign-chat', 'shared-child'}
    assert await Chats.count_all_chats_by_folder_id('FB', user_id=USER) == 2

    # Another user's internal V2 session must never be projected into this viewer's sidebar.
    db.add_all(
        [
            Chat(
                id='foreign-v2',
                user_id='other-user',
                title='foreign internal',
                chat={},
                folder_id='FB',
                meta={'internal': True, 'agent_v2': {}},
                archived=False,
                created_at=1,
                updated_at=1,
            ),
            SubagentV2Session(
                id='foreign-s',
                user_id='other-user',
                agent_id='b',
                agent_name='b',
                chat_id='foreign-v2',
                source_folder_id='X',
                target_folder_id='FB',
                call_chain=[],
                status='completed',
                created_at=1,
                updated_at=1,
            ),
        ]
    )
    await db.commit()
    fb_rows_after = await Chats.get_all_chats_by_folder_id('FB', skip=0, limit=10, user_id=USER)
    assert {row['id'] for row in fb_rows_after} == {'foreign-chat', 'shared-child'}
    assert await Chats.count_all_chats_by_folder_id('FB', user_id=USER) == 2

    # Source Folder A also sees the same internal child when mutually allowed.
    fa_rows = await Chats.get_all_chats_by_folder_id('FA', skip=0, limit=10, user_id=USER)
    assert {row['id'] for row in fa_rows} == {'normal-fa', 'shared-child'}
    assert await Chats.count_all_chats_by_folder_id('FA', user_id=USER) == 2

    # Workspace/board mode filters before paging and returns a matching total.
    page, total = await Chats.get_folder_chat_page('FA', USER, skip=0, limit=10)
    assert {row['id'] for row in page} == {'normal-fa', 'shared-child'}
    assert total == 2
