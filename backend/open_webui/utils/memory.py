from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import false, true
from open_webui.models.chats import Chat, Chats
from open_webui.models.config import Config
from open_webui.models.folders import FolderModel, Folders
from open_webui.models.memories import Memories, MemoryModel
from open_webui.tools.builtin_i18n import normalize_tool_language, resolve_tool_language
from open_webui.utils.access_control import has_permission
from open_webui.utils.access_control.folders import has_folder_access, has_folder_write_access
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.json_codec import JSONCodec
from open_webui.utils.misc import get_content_from_message, get_last_user_message_item

log = logging.getLogger(__name__)

MEMORY_CONTEXT_OPEN = '<memory_context>'
MEMORY_CONTEXT_CLOSE = '</memory_context>'


def clean_memory_content(content: str | None) -> str:
    value = (content or '').strip()
    if not value:
        raise HTTPException(status_code=400, detail='Memory content cannot be empty')
    return value


def clean_memory_path(path: str | None) -> str | None:
    value = re.sub(r'/+', '/', (path or '').strip().strip('/'))
    if not value:
        return None
    parts = value.split('/')
    if any(part in {'', '.', '..'} for part in parts) or any(ord(char) < 32 for char in value):
        raise HTTPException(status_code=400, detail='Invalid memory path')
    return value


def memory_vector_text(content: str, path: str | None = None) -> str:
    path = clean_memory_path(path)
    return f'{path}\n{content}' if path else content


def memory_label(memory) -> str:
    label = f'{memory.path}: {memory.content}' if memory.path else memory.content
    user = getattr(memory, 'user', None)
    return f'{label} (added by {user.name})' if memory.folder_id and user else label


def _path_parts(path: str | None) -> list[str]:
    return [part for part in (path or '').split('/') if part]


def _parent_path(path: str | None) -> str | None:
    parts = _path_parts(path)
    return '/'.join(parts[:-1]) if len(parts) > 1 else None


def _path_rank(memory_path: str | None, lookup_path: str | None) -> tuple | None:
    if not lookup_path:
        return None

    memory_path = clean_memory_path(memory_path)
    lookup_path = clean_memory_path(lookup_path)
    if not memory_path or not lookup_path:
        return None

    if memory_path == lookup_path:
        return (0, 0)
    if memory_path.startswith(f'{lookup_path}/'):
        return (1, len(_path_parts(memory_path)) - len(_path_parts(lookup_path)))
    if lookup_path.startswith(f'{memory_path}/'):
        return (2, len(_path_parts(lookup_path)) - len(_path_parts(memory_path)))
    if _parent_path(memory_path) and _parent_path(memory_path) == _parent_path(lookup_path):
        return (3, 0)

    memory_parts = set(_path_parts(memory_path))
    lookup_parts = set(_path_parts(lookup_path))
    shared = len(memory_parts & lookup_parts)
    if shared:
        return (4, -shared)
    if _path_parts(memory_path)[-1:] == _path_parts(lookup_path)[-1:]:
        return (5, 0)

    return None


def _memory_matches_query(memory, query: str) -> bool:
    value = query.strip().lower()
    if not value:
        return True
    return value in (memory.content or '').lower() or value in (memory.path or '').lower()


def search_memory_rows(
    memories: list,
    *,
    query: str | None = None,
    path: str | None = None,
    memory_id: str | None = None,
    memory_type: str = 'all',
    limit: int = 20,
) -> list:
    rows = list(memories or [])
    if memory_id:
        rows = [memory for memory in rows if memory.id == memory_id]
    if memory_type != 'all':
        rows = [memory for memory in rows if memory.type == memory_type]

    query = (query or '').strip()
    lookup_path = clean_memory_path(path)
    if lookup_path:
        basename = _path_parts(lookup_path)[-1] if _path_parts(lookup_path) else lookup_path

        def related(memory) -> bool:
            rank = _path_rank(memory.path, lookup_path)
            if rank is not None:
                return True
            haystack = f'{memory.path or ""}\n{memory.content or ""}'.lower()
            return lookup_path.lower() in haystack or basename.lower() in haystack

        rows = [memory for memory in rows if related(memory)]

    if query:
        rows = [memory for memory in rows if _memory_matches_query(memory, query)]

    def sort_key(memory):
        rank = _path_rank(memory.path, lookup_path) if lookup_path else None
        return rank if rank is not None else (9, 0), -(memory.updated_at or 0), memory.id or ''

    return sorted(rows, key=sort_key)[: max(1, min(limit or 20, 100))]


def list_memory_path_groups(
    memories: list,
    *,
    query: str = '',
    memory_type: str = 'all',
    limit: int = 100,
) -> dict:
    rows = [
        memory
        for memory in (memories or [])
        if (memory_type == 'all' or memory.type == memory_type) and _memory_matches_query(memory, query)
    ]
    grouped: dict[tuple[str | None, str], dict] = {}
    for memory in rows:
        key = (memory.path, memory.type)
        group = grouped.setdefault(
            key,
            {
                'path': memory.path,
                'type': memory.type,
                'count': 0,
                'updated_at': 0,
                'children': [],
            },
        )
        group['count'] += 1
        group['updated_at'] = max(group['updated_at'], memory.updated_at or 0)

    paths = [path for path, _ in grouped if path]
    for group in grouped.values():
        path = group['path']
        if not path:
            continue
        prefix = f'{path}/'
        children = []
        for candidate in paths:
            if not candidate.startswith(prefix):
                continue
            remainder = candidate[len(prefix) :]
            child = f'{prefix}{remainder.split("/", 1)[0]}'
            if child not in children:
                children.append(child)
        group['children'] = children[:20]

    groups = sorted(grouped.values(), key=lambda item: item['updated_at'], reverse=True)
    return {'paths': groups[: max(1, min(limit or 100, 500))], 'count': len(groups)}


def read_memory_path_rows(
    memories: list,
    *,
    path: str,
    memory_type: str = 'all',
    include_children: bool = True,
    limit: int = 50,
) -> dict:
    lookup_path = clean_memory_path(path)
    if not lookup_path:
        raise HTTPException(status_code=400, detail='Memory path is required')

    rows = [memory for memory in (memories or []) if memory_type == 'all' or memory.type == memory_type]
    path_set = {memory.path for memory in rows if memory.path}
    parents = [
        '/'.join(_path_parts(lookup_path)[:idx])
        for idx in range(1, len(_path_parts(lookup_path)))
        if '/'.join(_path_parts(lookup_path)[:idx]) in path_set
    ]
    children = sorted(
        {
            f'{lookup_path}/{memory.path[len(lookup_path) + 1 :].split("/", 1)[0]}'
            for memory in rows
            if memory.path and memory.path.startswith(f'{lookup_path}/')
        }
    )

    def selected(memory) -> bool:
        if memory.path == lookup_path:
            return True
        if memory.path in parents:
            return True
        return bool(include_children and memory.path and memory.path.startswith(f'{lookup_path}/'))

    selected_rows = [memory for memory in rows if selected(memory)]

    def sort_key(memory):
        if memory.path == lookup_path:
            return (0, 0, -(memory.updated_at or 0), memory.id or '')
        if memory.path and memory.path.startswith(f'{lookup_path}/'):
            return (1, len(_path_parts(memory.path)), -(memory.updated_at or 0), memory.id or '')
        return (2, -len(_path_parts(memory.path)), -(memory.updated_at or 0), memory.id or '')

    return {
        'path': lookup_path,
        'parents': parents,
        'children': children[:50],
        'memories': sorted(selected_rows, key=sort_key)[: max(1, min(limit or 50, 100))],
    }


def memory_path_hints(query: str, memories: list, limit: int = 6) -> list[str]:
    lowered = (query or '').lower()
    if not lowered:
        return []

    hints: list[str] = []
    for memory in sorted(memories or [], key=lambda item: (item.path or '', item.content or '', item.id or '')):
        path = memory.path
        if not path or path in hints:
            continue
        parts = _path_parts(path)
        last = parts[-1] if parts else path
        if path.lower() in lowered or last.lower() in lowered:
            hints.append(path)
        elif any(len(part) >= 3 and part.lower() in lowered for part in parts):
            hints.append(path)
        if len(hints) >= limit:
            break
    return hints


async def get_memory_folder(user, metadata: dict | None) -> FolderModel | None:
    """The folder a chat's memories belong to: the saved chat's folder, else the one a temporary chat names."""
    metadata = metadata or {}
    chat_id = metadata.get('chat_id')
    folder_id = await Chats.get_chat_folder_id(chat_id, None) if is_saved_chat_id(chat_id) else None
    folder_id = folder_id or metadata.get('folder_id')
    folder = await Folders.get_folder_by_id(folder_id) if folder_id else None
    if not folder or (user.role != 'admin' and not await has_folder_access(user.id, folder, 'read', db=None)):
        return None
    return folder


async def get_memory_folder_chain(user, folder: FolderModel | None) -> list[FolderModel]:
    """The chat's folders, outermost first. A parent the user cannot read ends the chain."""
    chain = []
    seen_ids = set()
    while folder and folder.id not in seen_ids:
        seen_ids.add(folder.id)
        chain.append(folder)
        parent = await Folders.get_folder_by_id(folder.parent_id) if folder.parent_id else None
        if parent and user.role != 'admin' and not await has_folder_access(user.id, parent, 'read', db=None):
            parent = None
        folder = parent
    chain.reverse()
    return chain


MEMORY_ACCOUNT_TARGET = 'account'
MEMORY_CHAT_TARGET = 'chat'
MEMORY_FOLDER_TARGET = 'folder'  # whichever folder the chat itself is in
FOLDER_TARGET_PREFIX = 'folder:'


def folder_memory_target(folder_id: str) -> str:
    return f'{FOLDER_TARGET_PREFIX}{folder_id}'


def _optional_bool(value) -> bool | None:
    return value if isinstance(value, bool) else None


def normalize_memory_policy(raw) -> dict:
    """Shape-only validation of a stored or requested policy; ``None`` leaves that source at its default."""
    raw = raw if isinstance(raw, dict) else {}
    raw_folders = raw.get('folders')
    folders = (
        {str(folder_id): enabled for folder_id, enabled in raw_folders.items() if isinstance(enabled, bool)}
        if isinstance(raw_folders, dict)
        else {}
    )
    write_target = raw.get('write_target')
    is_folder_target = (
        isinstance(write_target, str)
        and write_target.startswith(FOLDER_TARGET_PREFIX)
        and len(write_target) > len(FOLDER_TARGET_PREFIX)
    )
    valid_target = isinstance(write_target, str) and (
        write_target in {MEMORY_ACCOUNT_TARGET, MEMORY_CHAT_TARGET, MEMORY_FOLDER_TARGET}
        or is_folder_target
    )
    return {
        'account': _optional_bool(raw.get('account')),
        'chat': _optional_bool(raw.get('chat')),
        'folders': folders,
        'write_target': write_target if valid_target else None,
    }


async def user_memory_defaults(user) -> dict:
    """Defaults for new chats: the account and chat sources and the write target. The old ``memory`` bool sets none."""
    settings = getattr(user, 'settings', None)
    ui = getattr(settings, 'ui', None) if settings is not None else None
    ui = ui if isinstance(ui, dict) else {}
    defaults = await Config.get('ui.default_interface_settings')
    defaults = defaults if isinstance(defaults, dict) else {}
    own = normalize_memory_policy(ui.get('memory_policy'))
    inherited = normalize_memory_policy(defaults.get('memory_policy'))

    def pick(key):
        return own[key] if own[key] is not None else inherited[key]

    return {
        'account': pick('account') is True,
        'chat': pick('chat') if pick('chat') is not None else True,
        'write_target': pick('write_target') or MEMORY_CHAT_TARGET,
    }


def folder_memory_default(folder: FolderModel) -> bool:
    policy = (folder.data or {}).get('memory_policy')
    return isinstance(policy, dict) and policy.get('default_enabled') is True


@dataclass
class MemoryPolicy:
    """Which memory sources one chat may use. Resolved by ``resolve_memory_policy``; never trusted from the client."""

    chat_id: str | None = None
    account: bool = False
    chat: bool = False
    folders: list[tuple[FolderModel, bool]] = field(default_factory=list)  # root to leaf
    write_target: str | None = None  # 'chat', 'account' or 'folder:<id>'; None disables adding
    search_account: bool = False
    search_folder_ids: list[str] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return self.account or self.chat or bool(self.folder_ids)

    @property
    def folder_ids(self) -> list[str]:
        return [folder.id for folder, enabled in self.folders if enabled]

    @property
    def cross_chat(self) -> bool:
        return self.search_account or bool(self.search_folder_ids)

    def allows(self, source: str) -> bool:
        if source == MEMORY_ACCOUNT_TARGET:
            return self.account
        if source == MEMORY_CHAT_TARGET:
            return self.chat
        return source.startswith(FOLDER_TARGET_PREFIX) and source[len(FOLDER_TARGET_PREFIX) :] in self.folder_ids

    def write_scope(self) -> tuple[str | None, str | None]:
        """The ``(folder_id, chat_id)`` new memories get for this chat's write target."""
        target = self.write_target
        if target and target.startswith(FOLDER_TARGET_PREFIX):
            return target[len(FOLDER_TARGET_PREFIX) :], None
        return None, self.chat_id if target == MEMORY_CHAT_TARGET else None

    async def visible_memories(self, user_id: str) -> list[MemoryModel]:
        return (
            await Memories.get_chat_memories(
                user_id,
                include_account=self.account,
                folder_ids=self.folder_ids,
                chat_id=self.chat_id if self.chat else None,
            )
            or []
        )


async def resolve_memory_policy(user, metadata: dict | None) -> MemoryPolicy:
    """The memory sources for the chat making this request.

    Saved chats use the policy stored on them; temporary chats may send one. Either way every folder source must be in
    the chat's own folder chain, and the write target must be an enabled source. ``folder`` means the chat's own folder.
    """
    metadata = metadata or {}
    chat_id = metadata.get('chat_id')
    defaults = await user_memory_defaults(user)
    own_folder = await get_memory_folder(user, metadata)
    chain = await get_memory_folder_chain(user, own_folder)

    stored = None
    if is_saved_chat_id(chat_id):
        stored = await Chats.get_chat_memory_policy(chat_id, user.id)
        if stored is None:
            stored = await Chats.get_chat_memory_policy(chat_id)
    override = normalize_memory_policy(stored if stored is not None else metadata.get('memory_policy'))

    account = override['account'] if override['account'] is not None else defaults['account']
    chat = override['chat'] if override['chat'] is not None else defaults['chat']
    folders = []
    for folder in chain:
        enabled = override['folders'].get(folder.id)
        folders.append((folder, enabled if enabled is not None else folder_memory_default(folder)))

    policy = MemoryPolicy(
        chat_id=chat_id,
        account=account,
        chat=chat,
        folders=folders,
        search_account=account,
        search_folder_ids=[folder.id for folder, enabled in folders if enabled],
    )

    # The write target must be an enabled source. An unusable one falls back to the chat, never to a wider scope.
    def usable(target: str | None) -> bool:
        if target == MEMORY_CHAT_TARGET:
            return policy.chat and is_saved_chat_id(chat_id)
        return target is not None and policy.allows(target)

    write_target = override['write_target'] or defaults['write_target']
    if write_target == MEMORY_FOLDER_TARGET:
        write_target = folder_memory_target(own_folder.id) if own_folder else None
    if not usable(write_target):
        write_target = MEMORY_CHAT_TARGET
    policy.write_target = write_target if usable(write_target) else None
    return policy


async def scoped_memory_operations(user, metadata: dict | None, operations: list[dict]) -> set[str]:
    """Point the operations' additions at the chat's write target; return the ids of memories it may change."""
    policy = await resolve_memory_policy(user, metadata)
    if not policy.write_target and any(operation.get('action') == 'add' for operation in operations):
        raise HTTPException(status_code=403, detail='Adding memories is disabled for this chat')
    folder_id, chat_id = policy.write_scope()
    if folder_id and any(operation.get('action') == 'add' for operation in operations):
        if user.role != 'admin' and not await has_folder_write_access(user.id, folder_id):
            raise HTTPException(status_code=403, detail='Adding memories is not permitted in this folder')
    for operation in operations:
        if operation.get('action') == 'add':
            operation['folder_id'] = folder_id
            operation['chat_id'] = chat_id
    return {memory.id for memory in await policy.visible_memories(user.id)}


async def get_chat_search_condition(user, metadata: dict | None):
    """Past chats this chat may look up: the user's own with the account source, else the enabled folders'."""
    policy = await resolve_memory_policy(user, metadata)
    if policy.search_account:
        return true()
    if policy.search_folder_ids:
        return Chat.folder_id.in_(policy.search_folder_ids)
    return false()


def render_memory_context(rendered: str, sources: set[str]) -> str:
    return f'{MEMORY_CONTEXT_OPEN[:-1]} sources="{",".join(sorted(sources))}">\n{rendered}\n{MEMORY_CONTEXT_CLOSE}'


def recall_sources(result: str) -> list[str] | None:
    """Sources named by a saved recall result; None for results saved before recalls recorded their sources."""
    match = re.match(rf'{re.escape(MEMORY_CONTEXT_OPEN[:-1])} sources="([^"]*)">', result or '')
    return match.group(1).split(',') if match and match.group(1) else ([] if match else None)


def _recall_output_text(item: dict) -> str:
    output = item.get('output')
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return '\n'.join(
            part.get('text', '')
            for part in output
            if isinstance(part, dict) and part.get('type') in {'input_text', 'text', 'output_text'}
        )
    return ''


def _without_context_summary(message: dict) -> dict:
    if not isinstance(message, dict):
        return message
    keys = {'contextSummary', 'context_summary', 'contextSummaryReplyId'}
    cleaned = {key: value for key, value in message.items() if key not in keys} if keys & message.keys() else message
    output = cleaned.get('output')
    if not isinstance(output, list):
        return cleaned
    output_changed = False
    cleaned_output = []
    for item in output:
        if isinstance(item, dict) and item.get('type') == 'open_webui:context_compaction' and item.get('summary'):
            item = {key: value for key, value in item.items() if key != 'summary'}
            output_changed = True
        cleaned_output.append(item)
    return {**cleaned, 'output': cleaned_output} if output_changed else cleaned


def _prune_stored_recall_outputs(messages: list[dict], policy: MemoryPolicy) -> tuple[list[dict], bool]:
    """Apply the source check before stored output conversion; also report whether anything was removed."""
    result = []
    removed = False
    for message in messages:
        output = message.get('output')
        if not isinstance(output, list):
            result.append(message)
            continue
        recall_ids = {
            item.get('call_id') or item.get('id')
            for item in output
            if isinstance(item, dict) and item.get('type') == 'function_call' and item.get('name') == 'recall_memories'
        }
        stale_ids = {
            item.get('call_id')
            for item in output
            if isinstance(item, dict)
            and item.get('type') == 'function_call_output'
            and item.get('call_id') in recall_ids
            and (
                (sources := recall_sources(_recall_output_text(item))) is None
                or any(not policy.allows(source) for source in sources)
            )
        }
        if not stale_ids:
            result.append(message)
            continue
        removed = True
        # A call that carries only an id goes with its result too.
        kept_output = [
            item
            for item in output
            if not isinstance(item, dict) or (item.get('call_id') or item.get('id')) not in stale_ids
        ]
        if kept_output or (get_content_from_message(message) or '').strip():
            result.append({**message, 'output': kept_output})
    return result, removed


def has_recall_results(messages: list[dict] | None) -> bool:
    """Whether any message holds a ``recall_memories`` call; only then is there anything for pruning to remove."""
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        if any(
            (call.get('function') or {}).get('name') == 'recall_memories' for call in message.get('tool_calls') or []
        ):
            return True
        output = message.get('output')
        if isinstance(output, list) and any(
            isinstance(item, dict) and item.get('type') == 'function_call' and item.get('name') == 'recall_memories'
            for item in output
        ):
            return True
    return False


def prune_recall_results(messages: list[dict], policy: MemoryPolicy) -> list[dict]:
    """Drop earlier ``recall_memories`` results that name a source this chat can no longer use.

    Legacy results without recorded sources are dropped too: they may hold account or folder memories that are now off.
    """
    messages, output_pruned = _prune_stored_recall_outputs(messages, policy)
    recall_ids = {
        tool_call.get('id')
        for message in messages
        for tool_call in message.get('tool_calls') or []
        if (tool_call.get('function') or {}).get('name') == 'recall_memories'
    }
    stale_ids = set()
    for message in messages:
        call_id = message.get('tool_call_id')
        if message.get('role') == 'tool' and call_id in recall_ids:
            sources = recall_sources(get_content_from_message(message) or '')
            if sources is None or any(not policy.allows(source) for source in sources):
                stale_ids.add(call_id)

    pruned = []
    for message in messages:
        if message.get('role') == 'tool' and message.get('tool_call_id') in stale_ids:
            continue
        if message.get('role') == 'assistant' and message.get('tool_calls'):
            kept = [tool_call for tool_call in message['tool_calls'] if tool_call.get('id') not in stale_ids]
            if len(kept) != len(message['tool_calls']):
                message = {**message, 'tool_calls': kept}
                if not kept and not (message.get('content') or '').strip():
                    continue
        pruned.append(message)
    # An existing checkpoint may already contain a stale recall, so force a fresh summary after pruning.
    if output_pruned or stale_ids:
        pruned = [_without_context_summary(message) for message in pruned]
    return pruned


def _without_recall_outputs(messages) -> list:
    """These messages without their earlier ``recall_memories`` calls and results; untouched ones keep their dicts."""
    kept = []
    for message in messages or []:
        output = message.get('output') if isinstance(message, dict) else None
        if isinstance(output, list):
            call_ids = {
                item.get('call_id')
                for item in output
                if isinstance(item, dict)
                and item.get('type') == 'function_call'
                and item.get('name') == 'recall_memories'
            }
            if call_ids:
                message = {**message, 'output': [item for item in output if item.get('call_id') not in call_ids]}
        # A summary may already contain recalled text; a new chat rebuilds its own checkpoint instead.
        message = _without_context_summary(message)
        kept.append(message)
    return kept


def without_chat_memory(chat: dict) -> dict:
    """A chat's content as a new chat starts from it: no memory overrides and none of the original's recalls."""
    chat = {**(chat or {})}
    chat.pop('memory_policy', None)
    if isinstance(chat.get('messages'), list):
        chat['messages'] = _without_recall_outputs(chat['messages'])
    history = chat.get('history')
    if isinstance(history, dict) and isinstance(history.get('messages'), dict):
        messages = history['messages']
        chat['history'] = {**history, 'messages': dict(zip(messages, _without_recall_outputs(messages.values())))}
    return chat


async def purge_chat_memories(chat_ids: list[str]) -> None:
    """Delete chat-scoped memories and their vectors when chats are deleted."""
    from open_webui.retrieval.vector.async_client import ASYNC_VECTOR_DB_CLIENT

    deleted = await Memories.delete_memories_by_chat_ids(chat_ids)
    for user_id, memory_ids in deleted.items():
        try:
            await ASYNC_VECTOR_DB_CLIENT.delete(collection_name=f'user-memory-{user_id}', ids=memory_ids)
        except Exception as e:
            log.error(f'Error deleting memory vectors for chat: {e}')


def validate_memory_operations(form_data) -> list[dict]:
    if not form_data.operations:
        raise HTTPException(status_code=400, detail='No memory operations provided')

    operations = []
    for operation in form_data.operations:
        op = operation.model_dump()
        action = op.get('action')

        if action == 'add':
            op['content'] = clean_memory_content(op.get('content'))
            op['type'] = Memories.normalize_memory_type(op.get('type'))
            op['path'] = clean_memory_path(op.get('path'))
        elif action == 'replace':
            if not op.get('id'):
                raise HTTPException(status_code=400, detail='Memory id is required for replace')
            op['content'] = clean_memory_content(op.get('content'))
            if op.get('type') is not None:
                op['type'] = Memories.normalize_memory_type(op.get('type'))
            if op.get('path') is None:
                op.pop('path')  # Left out: keep the saved path. An empty one clears it.
            else:
                op['path'] = clean_memory_path(op.get('path'))
        elif action == 'move':
            if not op.get('id'):
                raise HTTPException(status_code=400, detail='Memory id is required for move')
            op['path'] = clean_memory_path(op.get('path'))
        elif action == 'remove':
            if not op.get('id'):
                raise HTTPException(status_code=400, detail='Memory id is required for remove')
        else:
            raise HTTPException(status_code=400, detail=f'Unsupported memory operation: {action}')

        operations.append(op)

    return operations


def model_allows_memory(model: dict | None) -> bool:
    return ((model or {}).get('info', {}).get('meta', {}).get('capabilities') or {}).get('memory', True)


async def memory_context_enabled(user, features: dict, policy: MemoryPolicy | None) -> bool:
    """Whether this request asked for memory context, the user may have it, and the chat has a source to recall."""
    if policy is None or not (policy.enabled and features.get('memory')):
        return False
    if not (await Config.get('memories.enable') and await Config.get('memories.system_context.enable')):
        return False
    # features is client-supplied; re-check the permission the native FC path enforces.
    return getattr(user, 'role', None) == 'admin' or await has_permission(
        getattr(user, 'id', ''),
        'features.memories',
        await Config.get('user.permissions'),
    )


def memory_source(memory) -> str:
    """The policy source a memory row belongs to."""
    if memory.chat_id:
        return MEMORY_CHAT_TARGET
    return folder_memory_target(memory.folder_id) if memory.folder_id else MEMORY_ACCOUNT_TARGET


def _recall_sections(memories, sources: dict[str, str], query: str):
    """Lines to recall from the stored memories, by section: account, chat and each folder on their own."""
    # The neighborhood and context sections mix sources, so each section also records the sources it drew on.
    sections = {'account': [], 'chat': [], 'neighborhood': [], 'context': []}
    section_sources = {key: set() for key in sections}
    seen_ids = set()
    user_rows = sorted(
        (memory for memory in memories if memory.type == 'user'),
        key=lambda item: (item.path or '', item.updated_at or 0, item.id or ''),
    )
    for memory in user_rows:
        source = sources[memory.id]
        sections.setdefault(source, []).append(memory_label(memory))
        section_sources.setdefault(source, set()).add(source)
        seen_ids.add(memory.id)

    for hint in memory_path_hints(query, memories):
        for memory in search_memory_rows(memories, path=hint, memory_type='context', limit=4):
            if memory.id in seen_ids:
                continue
            seen_ids.add(memory.id)
            sections['neighborhood'].append(memory_label(memory))
            section_sources['neighborhood'].add(sources[memory.id])
    return sections, section_sources, seen_ids


def _add_vector_results(results, memories_by_id, sections, section_sources, seen_ids, visible_ids, sources) -> None:
    """Add the vector search's hits to the sections, keeping only those that belong to a visible source."""
    if not (results and hasattr(results, 'documents') and results.documents):
        return
    for doc_idx, doc in enumerate(results.documents[0]):
        if not doc:
            continue

        metadata = {}
        if results.metadatas and results.metadatas[0] and len(results.metadatas[0]) > doc_idx:
            metadata = results.metadatas[0][doc_idx] or {}

        memory_id = None
        if results.ids and results.ids[0] and len(results.ids[0]) > doc_idx:
            memory_id = results.ids[0][doc_idx]
        # A hit outside the enabled sources, or one that cannot be attributed to a source, is dropped.
        if memory_id in seen_ids or memory_id not in visible_ids or memory_id not in memories_by_id:
            continue
        seen_ids.add(memory_id)

        memory = memories_by_id[memory_id]
        key = memory_source(memory) if memory.type == 'user' else 'context'
        label = memory_label(memory)
        sections.setdefault(key, []).append(label)
        section_sources.setdefault(key, set()).add(sources[memory_id])


def _render_recall(
    policy: MemoryPolicy, sections: dict, sent: str, language: str | None = None
) -> list[tuple[str, str, list[str]]]:
    """The non-sent section labels as ``(source_key, title, labels)`` triples, in display order."""
    folder_names = {folder.id: folder.name for folder, _ in policy.folders}
    locale = normalize_tool_language(language)
    if locale == 'zh-CN':
        titles = {'account': '用户记忆', 'chat': '对话记忆', 'context': '相关上下文'}
        fallback_title = '关联记忆路径'
        folder_prefix = '分组记忆'
    elif locale == 'zh-TW':
        titles = {'account': '使用者記憶', 'chat': '對話記憶', 'context': '相關上下文'}
        fallback_title = '關聯記憶路徑'
        folder_prefix = '資料夾記憶'
    else:
        titles = {'account': 'User Memory', 'chat': 'Chat Memory', 'context': 'Relevant Context'}
        fallback_title = 'Memory Neighborhood'
        folder_prefix = 'Folder Memory'

    def title(key: str) -> str:
        if key.startswith(FOLDER_TARGET_PREFIX):
            folder_id = key[len(FOLDER_TARGET_PREFIX) :]
            sep = '：' if locale else ': '
            return f'{folder_prefix}{sep}{folder_names.get(folder_id, folder_id)}'
        return titles.get(key, fallback_title)

    parts = []
    order = [
        'account',
        *(folder_memory_target(folder_id) for folder_id in folder_names),
        'chat',
        'neighborhood',
        'context',
    ]
    for source_key in order:
        labels = [label for label in sections.get(source_key, []) if f'- {label}\n' not in sent]
        if labels:
            parts.append((source_key, title(source_key), labels))
    return parts


def _render_memory_parts(parts: list[tuple[str, list[str]]], limit: int) -> str:
    """Render memory sections within `limit` chars, keeping whole memories in the order given."""
    remaining_chars = limit + 2  # the first section has no leading blank line
    rendered_parts = []
    for title, labels in parts:
        kept = []
        for label in labels:
            label_chars = len(f'\n- {label}') + (0 if kept else len(f'\n\n[{title}]'))
            if label_chars <= remaining_chars:
                kept.append(label)
                remaining_chars -= label_chars
        if kept:
            ordered = sorted(kept, key=lambda memory: (memory.casefold(), memory))
            rendered_parts.append(f'[{title}]\n' + '\n'.join(f'- {memory}' for memory in ordered))
    return '\n\n'.join(rendered_parts)


async def recall_memories(
    request,
    messages: list[dict],
    user,
    model: dict | None = None,
    sent: str = '',
    policy: MemoryPolicy = None,
    language: str | None = None,
) -> str:
    """Recall the chat's enabled sources for the latest turn, leaving out lines already in the earlier recall `sent`."""
    if not model_allows_memory(model) or policy is None:
        return ''

    target = get_last_user_message_item(messages)
    if target is None:
        return ''

    user_messages = []
    for message in reversed(messages):
        if message.get('role') != 'user':
            continue

        content = get_content_from_message(message)
        if isinstance(content, str) and content.strip():
            user_messages.append(content.strip())

        if len(user_messages) >= 7:
            break

    query = '\n\n'.join(reversed(user_messages))[-4000:]
    if not query:
        return ''

    memories = await policy.visible_memories(user.id)
    memories_by_id = {memory.id: memory for memory in memories}
    visible_ids = {memory.id for memory in memories}
    sources = {memory.id: memory_source(memory) for memory in memories}
    results = None
    if memories:
        try:
            from open_webui.routers.memories import QueryMemoryForm, query_memory_rows

            # Memories from disabled sources are dropped below, so ask for more than are kept.
            results = await query_memory_rows(
                request, QueryMemoryForm(content=query, k=16), user, memories=memories
            )
        except Exception as e:
            log.debug(e)

    sections, section_sources, seen_ids = _recall_sections(memories, sources, query)
    _add_vector_results(results, memories_by_id, sections, section_sources, seen_ids, visible_ids, sources)

    if language is None:
        language = resolve_tool_language(extra_params={'__user__': user})
    parts = _render_recall(policy, sections, sent, language=language)
    if not parts:
        return ''

    config = await Config.get_many('memories.user_char_limit', 'memories.context_char_limit')
    try:
        user_limit = max(250, int(config.get('memories.user_char_limit') or 2000))
    except Exception:
        user_limit = 2000
    try:
        context_limit = max(250, int(config.get('memories.context_char_limit') or 2000))
    except Exception:
        context_limit = 2000

    user_parts = [(title, labels) for key, title, labels in parts if key in {'account', 'chat'}]
    context_parts = [(title, labels) for key, title, labels in parts if key not in {'account', 'chat'}]
    rendered = '\n\n'.join(
        part
        for part in (
            _render_memory_parts(user_parts, user_limit),
            _render_memory_parts(context_parts, context_limit),
        )
        if part
    ).strip()
    if not rendered:
        return ''

    used_sources = set()
    for key, title, _labels in parts:
        if f'[{title}]\n' in rendered:
            used_sources |= section_sources.get(key, set())
    return render_memory_context(rendered, used_sources)


async def add_memory_context(
    request, form_data: dict, user, model: dict | None = None, policy: MemoryPolicy = None, language: str | None = None
):
    context = await recall_memories(
        request, form_data.get('messages', []), user, model, policy=policy, language=language
    )
    target = get_last_user_message_item(form_data.get('messages', []))
    if context and target is not None:
        content = target.get('content') or ''
        target['content'] = (
            [*content, {'type': 'text', 'text': context}] if isinstance(content, list) else f'{content}\n{context}'
        )
    return form_data


async def review_memory_after_turn(
    *,
    request,
    user,
    model: dict | None,
    metadata: dict,
    form_data: dict,
    assistant_message: dict,
    messages: list[dict],
) -> None:
    if not model_allows_memory(model):
        return

    features = metadata.get('features') or {}
    if not features.get('memory'):
        return

    assistant_content = get_content_from_message(assistant_message)
    if not isinstance(assistant_content, str) or not assistant_content.strip():
        return

    config = await Config.get_many(
        'memories.enable',
        'memories.background_review.enable',
        'user.permissions',
    )
    if not config.get('memories.enable') or not config.get('memories.background_review.enable'):
        return

    # features is client-supplied; re-check the permission the memory routes enforce.
    if user.role != 'admin' and not await has_permission(user.id, 'features.memories', config.get('user.permissions')):
        return

    # Cursor: the id of the last message a review covered. Only turns past the cursor are worth
    # reviewing again; the cursor advances after a review (successful or empty) but not on failure.
    chat_id = metadata.get('chat_id')
    cursor_id = None
    if is_saved_chat_id(chat_id):
        chat = await Chats.get_chat_by_id(chat_id)
        cursor_id = ((chat.chat or {}).get('memory_review') or {}).get('last_message_id') if chat else None

    last_message_id = next(
        (message.get('id') for message in reversed(messages) if message.get('id')), None
    )
    if last_message_id is not None and last_message_id == cursor_id:
        return  # nothing new since the last review (e.g. a regenerate of the same turn)

    _schedule_memory_review(
        chat_id,
        request=request,
        user=user,
        model=model,
        metadata=metadata,
        form_data=form_data,
        assistant_message=assistant_message,
        messages=messages,
        cursor_message_id=last_message_id,
    )


# One drain loop per chat: a single review runs at a time and newer turns only replace the
# pending slot, so a burst of turns collapses into one follow-up review of the latest state.
_memory_review_state: dict[str, dict] = {}


def _schedule_memory_review(chat_id, **review_kwargs) -> None:
    state = _memory_review_state.setdefault(chat_id, {'running': False, 'pending': None})
    state['pending'] = review_kwargs
    if state['running']:
        return
    state['running'] = True

    async def drain():
        try:
            while True:
                kwargs = state['pending']
                state['pending'] = None
                if kwargs is None:
                    break
                try:
                    await _review_memory(**kwargs)
                except Exception as e:
                    log.debug('Memory review failed: %s', e)
        finally:
            state['running'] = False
            if state['pending'] is None:
                _memory_review_state.pop(chat_id, None)

    asyncio.create_task(drain())


def _shorten(text: str) -> str:
    return f'{text[:1000]}\n...(truncated)...\n{text[-400:]}' if len(text) > 1600 else text


def _review_transcript(messages: list[dict], assistant_content: str) -> str:
    """The last few turns and the final answer, each shortened, as the text the review reads."""
    lines = []
    for message in messages[-16:]:
        role = message.get('role', '')
        content = message.get('content', '')
        if not isinstance(content, str):
            content = get_content_from_message(message) or ''
        content = content.strip()
        if role in {'user', 'assistant'} and content:
            lines.append(f'{role}: {_shorten(content)}')
    if assistant_content.strip():
        lines.append(f'assistant_final: {_shorten(assistant_content.strip())}')
    return '\n\n'.join(lines)


async def _review_memory_chat_exists(metadata: dict) -> bool:
    """Whether the chat a review belongs to still exists; a shared chat's replier does not own it."""
    chat_id = metadata.get('chat_id')
    return not is_saved_chat_id(chat_id) or await Chats.chat_exists(chat_id)


async def _review_memory(
    *,
    request,
    user,
    model: dict | None,
    metadata: dict,
    form_data: dict,
    assistant_message: dict,
    messages: list[dict],
    cursor_message_id: str | None = None,
) -> None:
    # A review may outlive its chat. Do not generate or write memories for a deleted chat.
    if not await _review_memory_chat_exists(metadata):
        return
    # Resolved again here: the chat's switches may have changed since the review was scheduled. Review adds
    # memories, so it needs a source to write to.
    policy = await resolve_memory_policy(user, metadata)
    if not policy.write_target:
        return
    existing_memories = await policy.visible_memories(user.id)
    existing_lines = [
        f'- id={memory.id} scope={"chat" if memory.chat_id else ("folder" if memory.folder_id else "account")} '
        f'type={memory.type} path={memory.path or ""} content={memory.content}'
        for memory in (existing_memories or [])[:80]
    ]

    assistant_content = get_content_from_message(assistant_message)
    if not isinstance(assistant_content, str):
        assistant_content = ''

    model_id = model.get('id') if isinstance(model, dict) else form_data.get('model')
    in_folder = bool(policy.write_target and policy.write_target.startswith(FOLDER_TARGET_PREFIX))
    operations = await _generate_memory_operations(
        request=request,
        user=user,
        model_id=model_id,
        metadata=metadata,
        in_folder=in_folder,
        existing_text='\n'.join(existing_lines) if existing_lines else '(none)',
        transcript=_review_transcript(messages, assistant_content),
    )
    if operations and await _review_memory_chat_exists(metadata):
        from open_webui.utils.auth import get_verified_user_by_id

        if not await get_verified_user_by_id(user.id):
            return
        from open_webui.routers.memories import UpdateMemoriesForm, apply_memory_updates

        await apply_memory_updates(
            request,
            UpdateMemoriesForm(operations=operations, source='background_review'),
            user,
            metadata=metadata,
        )

    # Advance the cursor only after the review finished (with or without operations), so a failed
    # review leaves the segment to be picked up by the next turn.
    chat_id = metadata.get('chat_id')
    if cursor_message_id and is_saved_chat_id(chat_id) and await _review_memory_chat_exists(metadata):
        await Chats.update_chat_by_id(
            chat_id, {'memory_review': {'last_message_id': cursor_message_id}}, touch=False
        )


async def _generate_memory_operations(
    *,
    request,
    user,
    model_id: str,
    metadata: dict,
    in_folder: bool,
    existing_text: str,
    transcript: str,
) -> list[dict[str, Any]]:
    from open_webui.utils.chat import generate_chat_completion

    locale = normalize_tool_language(resolve_tool_language(extra_params={'__user__': user}, metadata=metadata))

    if locale == 'zh-CN':
        folder_rule = (
            '\n- 新增的记忆会与所有能打开此分组的人共享。不要把 scope=account 记忆中的个人隐私细节复制进去。'
            if in_folder
            else ''
        )
        review_prompt = f"""回顾刚完成的这轮对话，判断是否需要修改长期记忆。

记忆类型：
- user：关于用户的持久事实、偏好或指令。
- context：其他可能有助于该用户后续对话的持久上下文。

规则：
- 保存能提升后续对话体验的长期细节。
- 除非用户明确要求记住，否则不要保存一次性活动、某顿饭、临时情绪、日常例行事务或其他短暂细节。
- 不要保存秘密、凭据、短暂的任务步骤或没有依据的猜测。
- 记忆有明确归属路径时使用 path。
- 没有明确归属位置时 path 留空。
- 已有记忆需要修改时，优先使用 replace/move/remove，而不是重复 add。
- 不要编造 type、status、trait、score、importance 或 stability 等字段结构。{folder_rule}
- 记忆 content 使用与用户对话一致的语言书写。
- 只返回如下格式的 JSON（字段名和枚举值保持不变）：
  {{"operations":[
    {{"action":"add","type":"user|context","path":"...","content":"..."}},
    {{"action":"replace","id":"...","type":"user|context","path":"...","content":"..."}},
    {{"action":"move","id":"...","path":"..."}},
    {{"action":"remove","id":"..."}}
  ]}}
- 没有需要记住的内容时返回空的 operations 数组。

现有记忆：
{existing_text}

对话内容：
{transcript}
"""
        system_content = '你是 Open WebUI 的私有记忆整理助手。只返回有效的 JSON。'
    elif locale == 'zh-TW':
        folder_rule = (
            '\n- 新增的記憶會與所有能開啟此資料夾的人共享。不要把 scope=account 記憶中的個人隱私細節複製進去。'
            if in_folder
            else ''
        )
        review_prompt = f"""回顧剛完成的這輪對話，判斷是否需要修改長期記憶。

記憶類型：
- user：關於使用者的持久事實、偏好或指令。
- context：其他可能有助於該使用者後續對話的持久上下文。

規則：
- 儲存能提升後續對話體驗的長期細節。
- 除非使用者明確要求記住，否則不要儲存一次性活動、某頓飯、臨時情緒、日常例行事務或其他短暫細節。
- 不要儲存秘密、憑證、短暫的任務步驟或沒有依據的猜測。
- 記憶有明確歸屬路徑時使用 path。
- 沒有明確歸屬位置時 path 留空。
- 已有記憶需要修改時，優先使用 replace/move/remove，而不是重複 add。
- 不要編造 type、status、trait、score、importance 或 stability 等欄位結構。{folder_rule}
- 記憶 content 使用與使用者對話一致的語言書寫。
- 只回傳如下格式的 JSON（欄位名稱和列舉值保持不變）：
  {{"operations":[
    {{"action":"add","type":"user|context","path":"...","content":"..."}},
    {{"action":"replace","id":"...","type":"user|context","path":"...","content":"..."}},
    {{"action":"move","id":"...","path":"..."}},
    {{"action":"remove","id":"..."}}
  ]}}
- 沒有需要記住的內容時回傳空的 operations 陣列。

現有記憶：
{existing_text}

對話內容：
{transcript}
"""
        system_content = '你是 Open WebUI 的私有記憶整理助手。只回傳有效的 JSON。'
    else:
        folder_rule = (
            '\n- Added memories are shared with everyone who can open this folder. '
            'Do not copy personal details from scope=account memories into them.'
            if in_folder
            else ''
        )
        review_prompt = f"""Review the completed conversation turn and decide whether long-term memory should change.

Memory types:
- user: durable facts, preferences, or instructions about the user.
- context: other durable context that may help future chats for this user account.

Rules:
- Save enduring details that can improve future conversations.
- Do not save one-off activity, meals, temporary mood, routine daily events, or other short-lived details
  unless the user explicitly asks to remember them.
- Do not save secrets, credentials, transient task steps, or unsupported guesses.
- Use path when there is a clear path for the memory.
- Leave path empty when there is no clear place for the memory.
- Prefer replace/move/remove over duplicate add when an existing memory should change.
- Do not invent type, status, trait, score, importance, or stability schemas.{folder_rule}
- Return only JSON in this shape:
  {{"operations":[
    {{"action":"add","type":"user|context","path":"...","content":"..."}},
    {{"action":"replace","id":"...","type":"user|context","path":"...","content":"..."}},
    {{"action":"move","id":"...","path":"..."}},
    {{"action":"remove","id":"..."}}
  ]}}
- Use an empty operations array if nothing should be remembered.

Existing memories:
{existing_text}

Conversation:
{transcript}
"""
        # LICENSE covers this Open WebUI system identifier.
        # Do not alter, remove, obscure, or replace it except as LICENSE permits:
        # https://docs.openwebui.com/license.
        system_content = "You are Open WebUI's private memory reviewer. Return only valid JSON."

    response = await generate_chat_completion(
        request,
        form_data={
            'model': model_id,
            'messages': [
                {
                    'role': 'system',
                    'content': system_content,
                },
                {'role': 'user', 'content': review_prompt},
            ],
            'stream': False,
            'metadata': {
                'task': 'memory_review',
                'chat_id': metadata.get('chat_id'),
                'message_id': metadata.get('message_id'),
            },
        },
        user=user,
    )

    if not isinstance(response, dict) or not response.get('choices'):
        return []

    response_message = response.get('choices', [{}])[0].get('message', {})
    content = response_message.get('content') or response_message.get('reasoning_content') or ''
    start = content.find('{')
    end = content.rfind('}')
    if start == -1 or end == -1 or end < start:
        return []

    try:
        parsed = JSONCodec.loads(content[start : end + 1])
    except Exception:
        return []

    operations = parsed.get('operations') if isinstance(parsed, dict) else None
    return operations if isinstance(operations, list) else []
