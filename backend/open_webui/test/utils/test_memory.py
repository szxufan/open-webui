"""The per-chat memory policy: which sources a chat sees and where it adds memories."""

from types import SimpleNamespace

import pytest

from open_webui.utils import memory as memory_utils
from open_webui.utils.memory import resolve_memory_policy

SAVED_CHAT = '11111111-1111-4111-8111-111111111111'


def folder(folder_id, parent_id=None, default_enabled=False, **extra):
    data = {'memory_policy': {'default_enabled': default_enabled}, **extra}
    return SimpleNamespace(id=folder_id, parent_id=parent_id, name=folder_id.title(), data=data)


def user(policy=None, role='user'):
    return SimpleNamespace(id='u1', role=role, settings=SimpleNamespace(ui={'memory_policy': policy} if policy else {}))


@pytest.fixture
def world(monkeypatch):
    """The chat, folder and config lookups the resolver makes, with what each returns held in a dict."""
    state = {
        'stored_policy': None,
        'chat_folder': None,
        'folders': {},
        'admin_defaults': {},
        'unreadable': set(),
        'chat_exists': True,
    }

    class Chats:
        async def get_chat_folder_id(self, chat_id, user_id):
            return state['chat_folder']

        async def get_chat_memory_policy(self, chat_id, user_id=None):
            return state['stored_policy']

        async def chat_exists(self, chat_id):
            # An exception in the state stands for a lookup that fails.
            if isinstance(state['chat_exists'], Exception):
                raise state['chat_exists']
            return state['chat_exists']

    class Folders:
        async def get_folder_by_id(self, folder_id, db=None):
            return state['folders'].get(folder_id)

    class Config:
        async def get(self, key):
            return state['admin_defaults'] if key == 'ui.default_interface_settings' else None

    async def has_folder_access(user_id, node, permission, db=None):
        return node.id not in state['unreadable']

    monkeypatch.setattr(memory_utils, 'Chats', Chats())
    monkeypatch.setattr(memory_utils, 'Folders', Folders())
    monkeypatch.setattr(memory_utils, 'Config', Config())
    monkeypatch.setattr(memory_utils, 'has_folder_access', has_folder_access)
    return state


def nested_world(state):
    state['folders'] = {
        'root': folder('root', default_enabled=False),
        'parent': folder('parent', 'root', default_enabled=True),
        'child': folder('child', 'parent', default_enabled=False),
        'sibling': folder('sibling', 'root', default_enabled=True),
    }
    state['chat_folder'] = 'child'
    return state


@pytest.mark.asyncio
async def test_a_chat_without_any_policy_uses_only_its_own_memories(world):
    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})

    assert (policy.account, policy.chat, policy.folder_ids) == (False, True, [])
    assert policy.write_target == 'chat'
    assert policy.enabled and not policy.cross_chat
    assert policy.write_scope() == (None, SAVED_CHAT)


@pytest.mark.asyncio
async def test_the_old_boolean_and_folder_only_settings_no_longer_choose_sources(world):
    world['chat_folder'] = 'legacy'
    world['folders'] = {'legacy': folder('legacy', memory='folder')}
    # How the old UI stored "Folder only": no policy, just the flag.
    world['folders']['legacy'].data.pop('memory_policy')
    old_user = SimpleNamespace(id='u1', role='admin', settings=SimpleNamespace(ui={'memory': True}))

    policy = await resolve_memory_policy(old_user, {'chat_id': SAVED_CHAT})

    assert policy.account is False
    assert policy.chat is True and policy.write_target == 'chat'
    assert [node.id for node, _ in policy.folders] == ['legacy']
    assert policy.folder_ids == []

    # An old opt-out is not a policy either, and neither is an administrator's old boolean.
    opted_out = SimpleNamespace(id='u1', role='admin', settings=SimpleNamespace(ui={'memory': False}))
    assert (await resolve_memory_policy(opted_out, {'chat_id': SAVED_CHAT})).chat is True
    world['admin_defaults'] = {'memory': False}
    assert (await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})).chat is True

    # A saved policy is what counts; an old flag next to it changes nothing.
    world['admin_defaults'] = {}
    world['folders']['legacy'].data = {'memory': 'folder', 'memory_policy': {'default_enabled': True}}
    saved = SimpleNamespace(
        id='u1',
        role='admin',
        settings=SimpleNamespace(ui={'memory': False, 'memory_policy': {'account': True, 'chat': True}}),
    )
    configured = await resolve_memory_policy(saved, {'chat_id': SAVED_CHAT})
    assert configured.account is True and configured.chat is True
    assert configured.folder_ids == ['legacy'] and configured.write_target == 'chat'


@pytest.mark.asyncio
async def test_each_folder_in_the_chain_is_its_own_source_outermost_first(world):
    nested_world(world)

    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})

    assert [(node.id, enabled) for node, enabled in policy.folders] == [
        ('root', False),
        ('parent', True),
        ('child', False),
    ]
    assert policy.search_folder_ids == ['parent']
    assert policy.allows('folder:parent') and not policy.allows('folder:child')
    assert not policy.allows('folder:sibling')


@pytest.mark.asyncio
async def test_a_saved_chat_overrides_each_source_and_ignores_folders_outside_its_chain(world):
    nested_world(world)
    world['stored_policy'] = {
        'account': True,
        'chat': False,
        'folders': {'root': True, 'parent': False, 'sibling': True},
    }

    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})

    assert (policy.account, policy.chat) == (True, False)
    assert [(node.id, enabled) for node, enabled in policy.folders] == [
        ('root', True),
        ('parent', False),
        ('child', False),
    ]
    assert policy.cross_chat


@pytest.mark.asyncio
async def test_an_empty_saved_policy_still_wins_over_the_request(world):
    world['stored_policy'] = {}

    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT, 'memory_policy': {'account': True}})

    assert policy.account is False


@pytest.mark.asyncio
async def test_a_temporary_chat_may_send_a_policy_but_never_writes_chat_memories(world):
    world['stored_policy'] = {'chat': False}

    policy = await resolve_memory_policy(
        user(), {'chat_id': 'temporary:session:1', 'memory_policy': {'account': True, 'chat': True}}
    )

    assert (policy.account, policy.chat) == (True, True)
    assert policy.write_target is None
    assert policy.write_scope() == (None, None)


@pytest.mark.asyncio
async def test_the_write_target_must_be_an_enabled_source(world):
    nested_world(world)
    base = {'chat_id': SAVED_CHAT}

    folder_target = await resolve_memory_policy(user(), {**base, 'memory_policy': {'write_target': 'folder:parent'}})
    assert folder_target.write_target == 'folder:parent'
    assert folder_target.write_scope() == ('parent', None)

    account_target = await resolve_memory_policy(
        user(), {**base, 'memory_policy': {'account': True, 'write_target': 'account'}}
    )
    assert account_target.write_target == 'account'
    assert account_target.write_scope() == (None, None)

    # The folder is off, so its target falls back to the chat rather than widening to the account.
    off_folder = await resolve_memory_policy(
        user(), {**base, 'memory_policy': {'account': True, 'write_target': 'folder:child'}}
    )
    assert off_folder.write_target == 'chat'

    # With the chat off too, nothing can be added.
    nowhere = await resolve_memory_policy(
        user(), {**base, 'memory_policy': {'chat': False, 'account': True, 'write_target': 'folder:child'}}
    )
    assert nowhere.write_target is None and nowhere.enabled


@pytest.mark.asyncio
async def test_the_folder_target_is_the_folder_the_chat_itself_is_in(world):
    nested_world(world)
    base = {'chat_id': SAVED_CHAT}
    to_folder = user({'write_target': 'folder'})

    # The chat's own folder is off, so the target falls back to the chat, not to the parent that is on.
    policy = await resolve_memory_policy(to_folder, base)
    assert policy.write_target == 'chat'
    assert policy.write_scope() == (None, SAVED_CHAT)

    # With its own folder on, that is where memories go.
    policy = await resolve_memory_policy(to_folder, {**base, 'memory_policy': {'folders': {'child': True}}})
    assert policy.write_target == 'folder:child'
    assert policy.write_scope() == ('child', None)

    # A chat outside every folder, or in one it cannot read, writes to itself.
    world['chat_folder'] = None
    assert (await resolve_memory_policy(to_folder, base)).write_target == 'chat'
    world['chat_folder'] = 'child'
    world['unreadable'] = {'child'}
    assert (await resolve_memory_policy(to_folder, base)).write_target == 'chat'

    # A temporary chat names its folder.
    temporary = await resolve_memory_policy(
        to_folder, {'folder_id': 'parent', 'memory_policy': {'write_target': 'folder'}}
    )
    assert temporary.write_target == 'folder:parent'
    assert temporary.write_scope() == ('parent', None)

    # An administrator's default works the same way.
    world['unreadable'] = set()
    world['admin_defaults'] = {'memory_policy': {'write_target': 'folder'}}
    world['stored_policy'] = {'folders': {'child': True}}
    inherited = await resolve_memory_policy(user(), base)
    assert inherited.write_target == 'folder:child'

    assert memory_utils.normalize_memory_policy({'write_target': 'folder'})['write_target'] == 'folder'


@pytest.mark.asyncio
async def test_user_defaults_fill_in_from_the_administrator_defaults(world):
    world['admin_defaults'] = {'memory_policy': {'account': True, 'chat': False, 'write_target': 'account'}}

    inherited = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})
    assert (inherited.account, inherited.chat, inherited.write_target) == (True, False, 'account')

    own = await resolve_memory_policy(user({'chat': True, 'write_target': 'chat'}), {'chat_id': SAVED_CHAT})
    assert (own.account, own.chat, own.write_target) == (True, True, 'chat')


@pytest.mark.asyncio
async def test_a_parent_the_user_cannot_read_ends_the_chain(world):
    nested_world(world)
    world['unreadable'] = {'root'}

    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})

    assert [node.id for node, _ in policy.folders] == ['parent', 'child']
    assert policy.search_folder_ids == ['parent']


@pytest.mark.asyncio
async def test_a_parent_loop_does_not_hang(world):
    world['chat_folder'] = 'a'
    world['folders'] = {'a': folder('a', 'b'), 'b': folder('b', 'a')}

    policy = await resolve_memory_policy(user(), {'chat_id': SAVED_CHAT})

    assert [node.id for node, _ in policy.folders] == ['b', 'a']


@pytest.mark.asyncio
async def test_history_search_opens_only_the_enabled_sources(world):
    nested_world(world)
    me = user()

    # Only a folder source is on: just that folder's chats.
    condition = await memory_utils.get_chat_search_condition(me, {'chat_id': SAVED_CHAT})
    assert 'folder_id IN' in str(condition)

    # The account source opens every one of the user's chats; the old folder-only flag excludes nothing.
    world['admin_defaults'] = {'memory_policy': {'account': True}}
    world['folders']['parent'].data = {'memory': 'folder'}
    assert str(await memory_utils.get_chat_search_condition(me, {'chat_id': SAVED_CHAT})) == 'true'

    # Chat memory alone opens no past chats.
    world['admin_defaults'] = {'memory_policy': {'account': False}}
    world['folders']['parent'].data = {'memory_policy': {'default_enabled': False}}
    assert str(await memory_utils.get_chat_search_condition(me, {'chat_id': SAVED_CHAT})) == 'false'


@pytest.mark.asyncio
async def test_a_review_treats_only_a_missing_chat_as_gone(world):
    exists = memory_utils._review_memory_chat_exists
    assert await exists({'chat_id': SAVED_CHAT})
    assert await exists({'chat_id': 'temporary:1:a'})

    world['chat_exists'] = False
    assert not await exists({'chat_id': SAVED_CHAT})

    # A failed lookup raises instead of reading as deleted, which would skip a live chat's review.
    world['chat_exists'] = RuntimeError('database unavailable')
    with pytest.raises(RuntimeError, match='database unavailable'):
        await exists({'chat_id': SAVED_CHAT})


def recall(*sources):
    return f'<memory_context sources="{",".join(sources)}">\n[User Memory]\n- prefers brief answers\n</memory_context>'


def history(result):
    """One assistant turn that recalled `result`, as the saved output is replayed to the model."""
    return [
        {'role': 'user', 'content': 'hello'},
        {
            'role': 'assistant',
            'content': None,
            'tool_calls': [{'id': 'fc1', 'type': 'function', 'function': {'name': 'recall_memories'}}],
        },
        {'role': 'tool', 'tool_call_id': 'fc1', 'content': result},
        {'role': 'assistant', 'content': 'earlier answer'},
    ]


def test_earlier_recalls_are_replayed_only_while_all_their_sources_are_on(world):
    policy = memory_utils.MemoryPolicy(account=True, chat=True)
    kept = history(recall('account', 'chat'))
    assert memory_utils.prune_recall_results(kept, policy) == kept

    turned_off = memory_utils.MemoryPolicy(account=False, chat=True)
    pruned = memory_utils.prune_recall_results(history(recall('account', 'chat')), turned_off)
    assert [message['role'] for message in pruned] == ['user', 'assistant']
    assert pruned[-1]['content'] == 'earlier answer'

    # An answer that also said something keeps its text once its recall goes.
    with_text = history(recall('chat'))
    with_text[1]['content'] = 'let me check'
    pruned = memory_utils.prune_recall_results(with_text, memory_utils.MemoryPolicy(chat=False))
    assert pruned[1] == {'role': 'assistant', 'content': 'let me check', 'tool_calls': []}


def test_recalls_saved_before_sources_were_recorded_are_not_replayed(world):
    legacy = history('<memory_context>\n[User Memory]\n- prefers brief answers\n</memory_context>')
    assert memory_utils.recall_sources(legacy[2]['content']) is None

    pruned = memory_utils.prune_recall_results(legacy, memory_utils.MemoryPolicy(account=True, chat=True))
    assert [message['role'] for message in pruned] == ['user', 'assistant']


def test_a_turn_that_only_recalled_drops_out_entirely_once_its_recall_is_stale(world):
    only_recall = history(recall('chat'))[:-1]
    pruned = memory_utils.prune_recall_results(only_recall, memory_utils.MemoryPolicy(chat=False))

    assert [message['role'] for message in pruned] == ['user']


def test_recall_sources_reads_what_a_result_names(world):
    assert memory_utils.recall_sources(recall('account')) == ['account']
    assert memory_utils.recall_sources(recall('folder:a', 'chat')) == ['folder:a', 'chat']


def test_rendered_recalls_round_trip_through_the_source_parser(world):
    rendered = memory_utils.render_memory_context('[User Memory]\n- brief', {'chat', 'account'})
    assert rendered.startswith('<memory_context sources="account,chat">')
    assert memory_utils.recall_sources(rendered) == ['account', 'chat']


def test_stored_recall_outputs_are_pruned_before_message_conversion(world):
    recalled = {
        'id': 'm1',
        'role': 'assistant',
        'content': '',
        'output': [
            {'type': 'function_call', 'call_id': 'fc1', 'name': 'recall_memories'},
            {
                'type': 'function_call_output',
                'call_id': 'fc1',
                'output': [{'type': 'input_text', 'text': recall('account')}],
            },
        ],
    }
    checkpoint = {
        'id': 'm0',
        'role': 'assistant',
        'content': 'checkpoint',
        'contextSummary': 'a summary that may contain the account recall',
        'contextSummaryReplyId': 'm0',
    }
    output_checkpoint = {
        'id': 'm2',
        'role': 'assistant',
        'content': 'tool checkpoint',
        'output': [
            {
                'type': 'open_webui:context_compaction',
                'call_id': 'cc1',
                'summary': 'output-only private summary',
            }
        ],
    }
    messages = [{'role': 'user', 'content': 'hello'}, checkpoint, output_checkpoint, recalled]
    kept = memory_utils.prune_recall_results(messages, memory_utils.MemoryPolicy(account=True))
    assert kept == messages
    pruned = memory_utils.prune_recall_results(messages, memory_utils.MemoryPolicy(account=False))
    assert len(pruned) == 3
    assert 'contextSummary' not in pruned[1] and 'contextSummaryReplyId' not in pruned[1]
    assert 'summary' not in pruned[2]['output'][0]
    assert checkpoint['contextSummary'] == 'a summary that may contain the account recall'
    assert output_checkpoint['output'][0]['summary'] == 'output-only private summary'
    assert len(recalled['output']) == 2


def test_a_recall_call_that_carries_only_an_id_is_removed_with_its_result(world):
    messages = [
        {'role': 'user', 'content': 'hello'},
        {
            'id': 'm1',
            'role': 'assistant',
            'content': '',
            'output': [
                {'type': 'function_call', 'id': 'fc1', 'name': 'recall_memories'},
                {'type': 'function_call_output', 'call_id': 'fc1', 'output': recall('account')},
            ],
        },
    ]

    pruned = memory_utils.prune_recall_results(messages, memory_utils.MemoryPolicy(account=False))

    assert [message['role'] for message in pruned] == ['user']


def test_recall_detection_sees_both_stored_formats_and_nothing_else(world):
    assert memory_utils.has_recall_results(history(recall('chat')))
    stored = [
        {
            'role': 'assistant',
            'content': '',
            'output': [{'type': 'function_call', 'call_id': 'fc1', 'name': 'recall_memories'}],
        }
    ]
    assert memory_utils.has_recall_results(stored)

    other_tool = history('an older chat')
    other_tool[1]['tool_calls'][0]['function']['name'] = 'search_chats'
    assert not memory_utils.has_recall_results(other_tool)
    assert not memory_utils.has_recall_results([{'role': 'user', 'content': recall('chat')}, 'not a message'])
    assert not memory_utils.has_recall_results([])


def test_a_new_chat_starts_without_the_originals_overrides_or_recalls(world):
    output = [
        {'type': 'function_call', 'call_id': 'fc1', 'name': 'recall_memories'},
        {'type': 'function_call_output', 'call_id': 'fc1', 'output': []},
        {'type': 'message', 'role': 'assistant', 'content': []},
    ]
    recalled = {
        'id': 'm1',
        'role': 'assistant',
        'output': output,
        'content': '',
        'contextSummary': 'private recalled fact',
        'contextSummaryReplyId': 'm0',
    }
    original = {
        'memory_policy': {'account': True},
        'messages': [recalled],
        'history': {'currentId': 'm1', 'messages': {'m1': recalled}},
    }

    forked = memory_utils.without_chat_memory(original)

    assert 'memory_policy' not in forked
    assert [item['type'] for item in forked['messages'][0]['output']] == ['message']
    assert [item['type'] for item in forked['history']['messages']['m1']['output']] == ['message']
    assert 'contextSummary' not in forked['messages'][0]
    assert 'contextSummaryReplyId' not in forked['history']['messages']['m1']
    # The original chat's messages are left as they were.
    assert len(original['messages'][0]['output']) == 3
