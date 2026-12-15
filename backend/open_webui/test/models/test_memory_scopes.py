"""Memory rows belong to an account, a folder or a chat; a chat sees only the scopes its policy opens."""

import asyncio
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from open_webui.internal.db import Base
from open_webui.models import memories as memories_module
from open_webui.models.chats import Chat
from open_webui.models.memories import Memories, MemoriesTable, Memory
from open_webui.models.users import User

USER = 'user-1'
OTHER = 'user-2'


def row(id, user_id=USER, folder_id=None, chat_id=None):
    return Memory(
        id=id,
        user_id=user_id,
        type='user',
        path=None,
        folder_id=folder_id,
        chat_id=chat_id,
        content=id,
        meta=None,
        updated_at=1,
        created_at=1,
    )


@pytest_asyncio.fixture
async def db(monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[Memory.__table__, Chat.__table__, User.__table__])
    session = AsyncSession(engine, expire_on_commit=False)

    @asynccontextmanager
    async def this_session(db=None):
        yield session

    monkeypatch.setattr(memories_module, 'get_async_db_context', this_session)
    session.add_all(
        [
            row('account'),
            row('folder-a', folder_id='A'),
            row('folder-b', folder_id='B'),
            row('chat-x', chat_id='X'),
            row('chat-y', chat_id='Y'),
            row('other-chat-x', user_id=OTHER, chat_id='X'),
        ]
    )
    session.add(Chat(id='X', user_id=USER, title='X', chat={}, created_at=1, updated_at=1))
    session.add(User(id=USER, name='User'))
    await session.commit()
    yield session
    await session.close()
    await engine.dispose()


async def ids(**scopes):
    return {memory.id for memory in await Memories.get_chat_memories(USER, **scopes)}


@pytest.mark.asyncio
async def test_a_chat_sees_the_account_folder_and_chat_scopes_it_was_given(db):
    assert await ids(include_account=True, folder_ids=['A'], chat_id='X') == {'account', 'folder-a', 'chat-x'}
    # The other folder, the other chat and the other user stay out, even with the same chat id.
    assert await ids(include_account=False, folder_ids=[], chat_id='X') == {'chat-x'}
    assert await ids(include_account=False) == set()


@pytest.mark.asyncio
async def test_the_old_folder_call_still_reads_the_account_and_that_folder(db):
    assert await ids(folder_id='A') == {'account', 'folder-a'}
    assert await ids(folder_id='A', folder_only=True) == {'folder-a'}


@pytest.mark.asyncio
async def test_adding_the_same_memory_to_two_chats_makes_two_rows(db):
    first = await Memories.apply_memory_operations(
        USER, [{'action': 'add', 'content': 'prefers brief answers', 'type': 'user', 'chat_id': 'X'}]
    )
    again = await Memories.apply_memory_operations(
        USER, [{'action': 'add', 'content': 'prefers brief answers', 'type': 'user', 'chat_id': 'X'}]
    )
    other = await Memories.apply_memory_operations(
        USER, [{'action': 'add', 'content': 'prefers brief answers', 'type': 'user', 'chat_id': 'Y'}]
    )

    assert [result['status'] for result in first] == ['created']
    assert [result['status'] for result in again] == ['skipped']
    assert [result['status'] for result in other] == ['created']
    assert len(await ids(include_account=False, chat_id='X')) == 2
    assert len(await ids(include_account=False, chat_id='Y')) == 2


@pytest.mark.asyncio
async def test_changes_only_reach_memories_the_chat_can_see(db):
    replace = {'action': 'replace', 'id': 'account', 'content': 'changed'}

    with pytest.raises(ValueError):
        await Memories.apply_memory_operations(USER, [replace], visible_ids={'chat-x'})

    results = await Memories.apply_memory_operations(USER, [{**replace, 'id': 'chat-x'}], visible_ids={'chat-x'})
    assert results[0]['memory'].content == 'changed'


@pytest.mark.asyncio
async def test_deleting_chats_removes_only_their_own_memories(db):
    deleted = await Memories.delete_memories_by_chat_ids(['X'])

    assert set(deleted) == {USER, OTHER}
    assert set(deleted[USER]) == {'chat-x'} and set(deleted[OTHER]) == {'other-chat-x'}
    assert await ids(include_account=True, folder_ids=['A', 'B'], chat_id='Y') == {
        'account',
        'folder-a',
        'folder-b',
        'chat-y',
    }


@pytest.mark.asyncio
async def test_a_write_tied_to_a_chat_requires_it_to_exist_without_requiring_ownership(db):
    operation = {'action': 'add', 'content': 'still relevant', 'chat_id': 'X'}
    # A shared chat's replier does not own the chat whose row is locked.
    created = await Memories.apply_memory_operations(OTHER, [operation], required_chat_id='X')
    assert created[0]['status'] == 'created'

    with pytest.raises(ValueError, match='Chat not found'):
        await Memories.apply_memory_operations(
            USER,
            [{**operation, 'content': 'orphaned'}],
            required_chat_id='missing',
        )
    memories = await Memories.get_chat_memories(USER, chat_id='X')
    assert 'orphaned' not in {memory.content for memory in memories}

    # Every chat-bound write is rejected when the chat is already gone; no orphan is inserted.
    with pytest.raises(ValueError, match='Chat not found'):
        await Memories.apply_memory_operations(
            USER, [{**operation, 'content': 'unattached'}], required_chat_id='missing'
        )
    memories = await Memories.get_chat_memories(USER, chat_id='X')
    assert 'unattached' not in {memory.content for memory in memories}


@pytest.mark.asyncio
async def test_concurrent_duplicate_adds_are_serialized_across_writer_instances(monkeypatch, tmp_path):
    database = tmp_path / 'memory.db'
    engine = create_async_engine(f'sqlite+aiosqlite:///{database.as_posix()}')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[Memory.__table__, User.__table__])
    async with AsyncSession(engine) as session:
        session.add(User(id=USER, name='User'))
        await session.commit()

    @asynccontextmanager
    async def new_session(db=None):
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(memories_module, 'get_async_db_context', new_session)
    operation = {'action': 'add', 'content': 'write once', 'type': 'user', 'chat_id': 'X'}
    writers = [MemoriesTable() for _ in range(5)]
    batches = await asyncio.gather(*(writer.apply_memory_operations(USER, [dict(operation)]) for writer in writers))
    statuses = [batch[0]['status'] for batch in batches]
    assert statuses.count('created') == 1
    assert statuses.count('skipped') == 4
    assert len(await Memories.get_chat_memories(USER, chat_id='X')) == 1
    await engine.dispose()
