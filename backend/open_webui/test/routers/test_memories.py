"""Chat-bound memory writes stay ordered with chat deletion and vector cleanup."""

import importlib
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.models.memories import MemoryModel

CHAT = '11111111-1111-4111-8111-111111111111'
USER = 'user-1'


@pytest.fixture
def tool_write(monkeypatch):  # noqa: C901 - one fixture wires the route's external collaborators
    events = ModuleType('open_webui.events')
    events.EVENTS = SimpleNamespace(MEMORY_CREATED='created', MEMORY_UPDATED='updated', MEMORY_DELETED='deleted')

    async def publish_event(*args, **kwargs):
        return None

    events.publish_event = publish_event
    vectors = ModuleType('open_webui.retrieval.vector.async_client')
    vectors.ASYNC_VECTOR_DB_CLIENT = SimpleNamespace(delete=None)
    folders = ModuleType('open_webui.routers.folders')

    async def check_folder_read_access(*args, **kwargs):
        return None

    folders.check_folder_read_access = check_folder_read_access
    auth = ModuleType('open_webui.utils.auth')
    auth.get_admin_user = lambda *args, **kwargs: None
    auth.get_verified_user = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, 'open_webui.events', events)
    monkeypatch.setitem(sys.modules, 'open_webui.retrieval.vector.async_client', vectors)
    monkeypatch.setitem(sys.modules, 'open_webui.routers.folders', folders)
    monkeypatch.setitem(sys.modules, 'open_webui.utils.auth', auth)
    memories_module = importlib.import_module('open_webui.routers.memories')

    state = {
        'chat_exists': [],
        'chat_at_apply': True,
        'required_chat_id': None,
        'purges': [],
        'deleted_rows': [],
        'deleted_vectors': [],
        'embedding_calls': 0,
        'upserts': 0,
    }

    async def allow(user):
        return None

    class Config:
        async def get(self, key):
            return None

    async def scoped_operations(user, metadata, operations):
        for operation in operations:
            if operation.get('action') == 'add':
                operation['chat_id'] = metadata.get('chat_id')
        return set()

    memory = MemoryModel(
        id='memory-1',
        user_id=USER,
        type='context',
        content='new memory',
        chat_id=None,
        created_at=1,
        updated_at=1,
    )

    async def apply_operations(user_id, operations, **kwargs):
        state['required_chat_id'] = kwargs.get('required_chat_id')
        # The model layer rejects a write whose chat is already gone.
        if not state['chat_at_apply']:
            raise ValueError(f'Chat not found: {kwargs.get("required_chat_id")}')
        return [{'action': 'add', 'status': 'created', 'memory': memory}]

    async def chat_exists(chat_id):
        return state['chat_exists'].pop(0) if state['chat_exists'] else True

    async def purge(chat_ids):
        state['purges'].append(chat_ids)

    async def delete_row(memory_id, user_id):
        state['deleted_rows'].append(memory_id)
        return True

    async def delete_vectors(**kwargs):
        state['deleted_vectors'].extend(kwargs.get('ids') or [])

    async def upsert(request, user, items):
        state['upserts'] += 1

    async def publish(*args, **kwargs):
        return None

    async def embed(*args, **kwargs):
        state['embedding_calls'] += 1
        return [0.1]

    monkeypatch.setattr(memories_module, 'check_memories_permission', allow)
    monkeypatch.setattr(memories_module, 'Config', Config())
    monkeypatch.setattr(memories_module, 'scoped_memory_operations', scoped_operations)
    monkeypatch.setattr(memories_module.Memories, 'apply_memory_operations', apply_operations)
    monkeypatch.setattr(memories_module.Memories, 'delete_memory_by_id_and_user_id', delete_row)
    monkeypatch.setattr(memories_module.Chats, 'chat_exists', chat_exists)
    monkeypatch.setattr(memories_module, 'purge_chat_memories', purge)
    monkeypatch.setattr(memories_module.ASYNC_VECTOR_DB_CLIENT, 'delete', delete_vectors)
    monkeypatch.setattr(memories_module, 'upsert_memory_vectors_or_reindex', upsert)
    monkeypatch.setattr(memories_module, 'publish_event', publish)

    request = SimpleNamespace(
        state=SimpleNamespace(metadata={'chat_id': CHAT}),
        app=SimpleNamespace(state=SimpleNamespace(EMBEDDING_FUNCTION=embed)),
    )
    form = memories_module.UpdateMemoriesForm(
        operations=[memories_module.MemoryOperationModel(action='add', content='new memory', type='context')],
        source='tool',
    )
    user = SimpleNamespace(id=USER, role='admin')
    return memories_module, request, form, user, state


@pytest.mark.asyncio
async def test_a_tool_write_missing_its_chat_is_compensated_before_embedding(tool_write):
    memories_module, request, form, user, state = tool_write
    state['chat_exists'] = [False]

    with pytest.raises(HTTPException) as error:
        await memories_module.update_memories(request, form, user)

    assert error.value.status_code == 404
    assert state['required_chat_id'] == CHAT
    assert state['purges'] == [[CHAT]]
    assert state['deleted_rows'] == ['memory-1']
    assert state['deleted_vectors'] == ['memory-1']
    assert state['embedding_calls'] == 0
    assert state['upserts'] == 0


@pytest.mark.asyncio
async def test_a_tool_write_cannot_revive_vectors_when_deletion_races_upsert(tool_write):
    memories_module, request, form, user, state = tool_write
    # After the DB write, before upsert, and after upsert: the last check sees the deletion.
    state['chat_exists'] = [True, True, False]

    with pytest.raises(HTTPException) as error:
        await memories_module.update_memories(request, form, user)

    assert error.value.status_code == 404
    assert state['embedding_calls'] == 1
    assert state['upserts'] == 1
    assert state['purges'] == [[CHAT]]
    assert state['deleted_rows'] == ['memory-1']
    assert state['deleted_vectors'] == ['memory-1']


@pytest.mark.asyncio
async def test_a_tool_write_succeeds_while_its_chat_still_exists(tool_write):
    memories_module, request, form, user, state = tool_write

    response = await memories_module.update_memories(request, form, user)

    assert response[0]['status'] == 'created'
    assert state['required_chat_id'] == CHAT
    assert state['upserts'] == 1
    assert state['purges'] == []
    assert state['deleted_rows'] == []
    assert state['deleted_vectors'] == []


@pytest.mark.asyncio
async def test_a_write_whose_chat_is_already_gone_never_lands(tool_write):
    memories_module, request, form, user, state = tool_write
    state['chat_at_apply'] = False

    with pytest.raises(HTTPException) as error:
        await memories_module.update_memories(request, form, user)

    assert error.value.status_code == 404
    # Nothing was written, so nothing is undone.
    assert state['purges'] == [] and state['deleted_rows'] == [] and state['deleted_vectors'] == []
    assert state['embedding_calls'] == 0 and state['upserts'] == 0


@pytest.mark.asyncio
async def test_a_failed_chat_lookup_never_purges_a_chat_that_may_still_exist(tool_write, monkeypatch):
    memories_module, request, form, user, state = tool_write

    async def lookup_fails(chat_id):
        raise RuntimeError('database unavailable')

    monkeypatch.setattr(memories_module.Chats, 'chat_exists', lookup_fails)

    with pytest.raises(RuntimeError, match='database unavailable'):
        await memories_module.update_memories(request, form, user)

    assert state['purges'] == [] and state['deleted_rows'] == [] and state['deleted_vectors'] == []
    assert state['upserts'] == 0
