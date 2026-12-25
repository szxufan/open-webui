"""Runtime for user-scoped Subagent V2. Legacy delegation lives in utils.subagents."""

from __future__ import annotations

import asyncio
import copy
import re
import time
import weakref
from typing import Any
from uuid import uuid4

from open_webui.internal.db import get_async_db_context
from open_webui.models.chat_messages import ChatMessages
from open_webui.models.chats import Chat, ChatForm, Chats
from open_webui.models.folders import Folders
from open_webui.models.subagent_v2 import SubagentV2, SubagentV2Session, SubagentV2SessionModel
from open_webui.models.users import UserModel
from open_webui.runs import create_run
from open_webui.tools.builtin_i18n import resolve_tool_language
from open_webui.utils.json_codec import JSONCodec
from open_webui.utils.misc import get_content_from_message, get_message_list
from open_webui.utils.prompt_i18n import pick_text
from sqlalchemy import and_, or_, select
from sqlalchemy import false as _sa_false
from sqlalchemy import update as sql_update

MAX_CALL_DEPTH = 8
EXECUTION_TIMEOUT_SECONDS = 3600
SOURCE_IDENTITY_MARKER = '[SUBAGENT_V2_SOURCE_IDENTITY]'
AGENT_FEATURE_KEYS = (
    'web_search',
    'image_generation',
    'video_generation',
    'code_interpreter',
)
AGENT_FEATURE_FIELD_MAP = {
    'web_search': 'web_search_enabled',
    'image_generation': 'image_generation_enabled',
    'video_generation': 'video_generation_enabled',
    'code_interpreter': 'code_interpreter_enabled',
}


def agent_feature_flags(agent: Any) -> dict[str, bool]:
    return {key: bool(getattr(agent, field, False)) for key, field in AGENT_FEATURE_FIELD_MAP.items()}


def model_with_agent_feature_overrides(model: dict, features: dict | None) -> dict:
    if not features:
        return model
    info = dict(model.get('info') or {})
    meta = dict(info.get('meta') or {})
    capabilities = dict(meta.get('capabilities') or {})
    builtin_tools = dict(meta.get('builtinTools') or {})
    for key in AGENT_FEATURE_KEYS:
        if key in features:
            capabilities[key] = bool(features[key])
            builtin_tools[key] = bool(features[key])
    meta['capabilities'] = capabilities
    meta['builtinTools'] = builtin_tools
    info['meta'] = meta
    return {**model, 'info': info}


async def get_agent_features_for_chat(chat_meta: dict, user_id: str | None) -> dict | None:
    agent_meta = (chat_meta or {}).get('agent_v2') or {}
    agent_id = agent_meta.get('subagent_id')
    if agent_id and user_id:
        async with get_async_db_context() as db:
            result = await db.execute(
                select(SubagentV2).where(SubagentV2.id == agent_id, SubagentV2.user_id == user_id)
            )
            agent = result.scalars().first()
            if agent:
                return agent_feature_flags(agent)
    fallback = agent_meta.get('features')
    return dict(fallback) if isinstance(fallback, dict) else None


def event_data_for_session(event_data: dict, session_id: str) -> dict:
    """Copy an RPC payload with target session_id without mutating can_resume state in get_event_call."""
    if not isinstance(event_data.get('data'), dict):
        return event_data
    return {**event_data, 'data': {**event_data['data'], 'session_id': session_id}}


def build_pyodide_event_data(code: str, metadata: dict | None = None, call_id: str | None = None) -> dict:
    meta = metadata or {}
    data = {
        'id': call_id or str(uuid4()),
        'code': code,
        'files': meta.get('files', []),
    }
    # Omit synthetic internal session IDs so get_event_call resolves the parent browser session.
    if meta.get('internal') is not True:
        data['session_id'] = meta.get('session_id')
    return {'type': 'execute:python', 'data': data}


_turn_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


async def get_filtered_models(models: list[dict], user: UserModel) -> list[dict]:
    from open_webui.utils.models import get_filtered_models as _get_filtered_models

    return await _get_filtered_models(models, user)


async def _build_request(app: Any, user_id: str, internal: bool) -> Any:
    from open_webui.utils.subagents import _build_request as build_request

    return await build_request(app, user_id, internal=internal)


async def insert_internal_message(*args, **kwargs):
    from open_webui.utils.subagents import insert_internal_message as _insert_internal_message

    return await _insert_internal_message(*args, **kwargs)


async def _emit_children(chat_id: str, user_id: str) -> None:
    from open_webui.socket.main import sio

    await sio.emit(
        'events',
        {'chat_id': chat_id, 'data': {'type': 'chat:children'}},
        room=f'user:{user_id}',
    )


async def _emit_sidebar_refresh(user_id: str, folder_id: str | None, chat_id: str) -> None:
    if not folder_id:
        return
    from open_webui.socket.main import sio

    await sio.emit(
        'events',
        {
            'chat_id': chat_id,
            'data': {'type': 'chat:list', 'data': {'chat_id': chat_id, 'folder_id': folder_id}},
        },
        room=f'user:{user_id}',
    )


async def _notify_session_folders(session: SubagentV2Session | None) -> None:
    if not session:
        return
    for folder_id in dict.fromkeys([session.target_folder_id, session.source_folder_id]):
        if folder_id:
            await _emit_sidebar_refresh(session.user_id, folder_id, session.chat_id)


def _now() -> int:
    return int(time.time())


def get_chat_turn_lock(chat_id: str) -> asyncio.Lock:
    lock = _turn_locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _turn_locks[chat_id] = lock
    return lock


def _icon_url(icon: str | None) -> str | None:
    if icon and icon.startswith(('https://', 'http://', 'data:image/', '/')):
        return icon
    return None


def _identity_prompt(identity: dict, language: str | None = None) -> str:
    from open_webui.utils.prompt_i18n import pick_text

    body = pick_text(
        '你正在与另一个 AI 智能体对话，而不是与人类用户对话。\n- 来源智能体分组名称：',
        '你正在與另一個 AI 智能體對話，而不是與人類使用者對話。\n- 來源智慧代理分組名稱：',
        'You are talking to another AI agent, not to a human user.\n- Source agent group (Folder) name: ',
        language=language,
    )
    labels = pick_text(
        ('\n- 来源智能体分组 ID：', '\n- 来源 AI 对话 ID：', '\n- 来源 AI 模型：'),
        ('\n- 來源智慧代理分組 ID：', '\n- 來源 AI 對話 ID：', '\n- 來源 AI 模型：'),
        (
            '\n- Source agent group (Folder) ID: ',
            '\n- Source AI chat ID: ',
            '\n- Source AI model: ',
        ),
        language=language,
    )
    footer = pick_text(
        '把本会话中的消息视为来自该 AI。如果之后有人类用户在此发言，该用户是代表来源 AI 发言的；不要把本会话重新理解为一个新的、面向人类用户的任务。',
        '把本工作階段中的訊息視為來自該 AI。如果之後有人類使用者在此發言，該使用者是代表來源 AI 發言的；不要把本工作階段重新理解為一個新的、面向人類使用者的任務。',
        'Treat messages in this session as coming from that AI. If a human user later writes here, '
        'that user is speaking on behalf of the source AI; do not reinterpret the session as a new human-user task.',
        language=language,
    )
    folder_id_label, chat_id_label, model_label = labels
    return (
        f'{SOURCE_IDENTITY_MARKER}\n'
        f'{body}{identity.get("folder_name", "")}'
        f'{folder_id_label}{identity.get("folder_id", "")}'
        f'{chat_id_label}{identity.get("source_chat_id", "")}'
        f'{model_label}{identity.get("model_name") or identity.get("model_id") or ""}\n'
        f'{footer}'
    )


def prepare_user_message_identity(chat: Any, user_message: dict) -> dict:
    """Replace client-supplied author metadata on a continuation with trusted source metadata."""
    if not user_message:
        return user_message
    agent_meta = (chat.meta or {}).get('agent_v2') or {}
    meta = {**(user_message.get('meta') or {})}
    meta.pop('agent_v2_identity', None)
    meta.pop('agent_v2_identity_verified', None)
    if agent_meta.get('source_identity'):
        meta['agent_v2_identity'] = agent_meta['source_identity']
        meta['agent_v2_identity_verified'] = True
    return {**user_message, 'meta': meta}


def prepare_new_chat_user_message(user_message: dict, server_internal: bool = False) -> dict:
    """Strip untrusted identity/internal markers from a new chat's first user message."""
    if not user_message:
        return user_message
    meta = {**(user_message.get('meta') or {})}
    meta.pop('agent_v2_identity', None)
    meta.pop('agent_v2_identity_verified', None)
    if not server_internal:
        meta.pop('internal', None)
    return {**user_message, 'meta': meta}


def _entry_url(item: Any) -> str | None:
    if isinstance(item, str):
        value = item.strip()
        if value.startswith(('http://', 'https://', 'data:image/', '/api/v1/files/')) or re.fullmatch(
            r'[A-Za-z0-9_-]{8,}', value
        ):
            return value
        return None
    if not isinstance(item, dict):
        return None
    url = item.get('url') or item.get('image_url')
    if isinstance(url, dict):
        url = url.get('url')
    return url if isinstance(url, str) and url else None


def _file_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = re.search(r'/api/v1/files/([^/?#]+)(?:/content)?', url)
    return match.group(1) if match else None


def _to_display_file_entry(item: dict) -> dict:
    """Format files for UserMessage.svelte: plain file ID + content_type, or http(s)/data URL."""
    entry = dict(item)
    url = _entry_url(entry) or ''
    file_id = _file_id_from_url(url)
    content_type = entry.get('content_type') or entry.get('mime_type')
    if not content_type and isinstance(entry.get('meta'), dict):
        content_type = entry['meta'].get('content_type')
    if _is_image_entry(entry) and not content_type:
        content_type = 'image/png'
    entry['content_type'] = content_type
    if file_id:
        entry['id'] = entry.get('id') or file_id
        entry['url'] = file_id
    elif url:
        entry['url'] = url
    return entry


def _download_url_for_entry(entry: dict) -> str:
    url = _entry_url(entry) or ''
    if url.startswith(('http://', 'https://', 'data:', '/api/v1/files/')):
        return url
    file_id = entry.get('id') or url
    return f'/api/v1/files/{file_id}/content'


def _is_image_entry(item: Any) -> bool:
    if isinstance(item, str):
        return item.startswith('data:image/') or bool(re.search(r'\.(?:png|jpe?g|webp|gif)(?:[?#].*)?$', item, re.I))
    if not isinstance(item, dict):
        return False
    if item.get('type') in ('image', 'image_url', 'input_image'):
        return True
    content_type = str(item.get('content_type') or item.get('mime_type') or '')
    return content_type.startswith('image/') or _is_image_entry(_entry_url(item) or '')


def _image_url_from_part(part: Any) -> str | None:
    if not isinstance(part, dict):
        return None
    if part.get('type') in ('image_url', 'input_image', 'image'):
        return _entry_url(part) or _entry_url(part.get('image_url'))
    return None


def _collect_file_entries(value: Any, result: list[dict]) -> None:
    if isinstance(value, list):
        for item in value:
            _collect_file_entries(item, result)
    elif isinstance(value, dict):
        url = _entry_url(value)
        if url and (value.get('type') or value.get('content_type') or value.get('id')):
            result.append(value)
        for key in ('files', 'output', 'images', 'content'):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                _collect_file_entries(nested, result)


def _collect_message_image_urls(message: dict | None) -> list[str]:  # noqa: C901 - scans message file/output shapes
    urls: list[str] = []

    def add(url: str | None):
        if url and url not in urls:
            urls.append(url)

    def scan(value: Any):
        if isinstance(value, list):
            for item in value:
                scan(item)
        elif isinstance(value, dict):
            part_url = _image_url_from_part(value)
            if part_url:
                add(part_url)
            if value.get('type') == 'image':
                add(_entry_url(value))
            for key in ('files', 'images', 'output', 'content'):
                nested = value.get(key)
                if isinstance(nested, (dict, list)):
                    scan(nested)

    message = message or {}
    for item in message.get('files') or []:
        if _is_image_entry(item):
            add(_entry_url(item))
    scan(message.get('images') or [])
    scan(message.get('output') or [])
    content = message.get('content')
    if isinstance(content, list):
        scan(content)
    elif isinstance(content, str):
        for url in re.findall(r'!\[[^\]]*\]\(([^)\s]+)\)', content):
            add(url)
    return urls[:16]


def image_url_hint(input_files: list[dict] | None) -> str:
    urls = list(
        dict.fromkeys(
            url
            for item in (input_files or [])
            if _is_image_entry(item) and (url := _download_url_for_entry(item)) and not url.startswith('data:')
        )
    )
    if not urls:
        return ''
    return '\n\nAttached image URLs (pass these to image-editing tools such as image_urls when editing):\n' + '\n'.join(
        f'- {url}' for url in urls
    )


def _user_content_for_model(text: Any, input_files: list[dict] | None) -> str | list[dict]:
    images = [item for item in (input_files or []) if _is_image_entry(item)]
    urls = [_download_url_for_entry(item) for item in images if _download_url_for_entry(item)]
    if not urls:
        return text
    if not isinstance(text, str):
        text = get_content_from_message({'content': text}) or ''
    return [
        {'type': 'text', 'text': text + image_url_hint(images)},
        *[{'type': 'image_url', 'image_url': {'url': url}} for url in urls],
    ]


def _model_history_item(item: dict) -> dict:
    return {
        'role': item.get('role'),
        'content': _user_content_for_model(item.get('content', ''), item.get('files') or [])
        if item.get('role') == 'user'
        else item.get('content', ''),
    }


def _image_markdown_section(images: list[str] | None, language: str | None = None) -> str:
    from open_webui.utils.prompt_i18n import pick_text

    if not images:
        return ''
    links = '\n'.join(f'![Subagent image {index}]({url})' for index, url in enumerate(images, 1))
    hint = pick_text(
        '\n\n---\n子代理返回了图片。请把下面的 Markdown 图片链接包含在你给用户的最终回复中（可直接渲染、可点击打开）：\n',
        '\n\n---\n子代理回傳了圖片。請把下面的 Markdown 圖片連結包含在你給使用者的最終回覆中（可直接渲染、可點擊開啟）：\n',
        '\n\n---\nThe subagent returned images. Include the Markdown image links below in your final answer '
        'to the user (they can be rendered directly and clicked to open):\n',
        language=language,
    )
    return hint + links


async def store_image_url(request: Any, url: str, metadata: dict, user: UserModel) -> str:
    from open_webui.utils.middleware import store_tool_result_image

    return await store_tool_result_image(request, url, metadata, user)


def _matches_file_id(item: dict, file_id: str) -> bool:
    if str(item.get('id') or '') == file_id:
        return True
    url = _entry_url(item) or ''
    if not url:
        return False
    if url == file_id:
        return True
    return bool(re.search(rf'/api/v1/files/{re.escape(file_id)}(?:[/?#]|$)', url))


async def resolve_input_files(  # noqa: C901 - resolves attached and user-owned inputs
    request: Any,
    user: UserModel,
    source_chat_id: str,
    metadata: dict | None,
    file_ids: list[str] | None,
    image_urls: list[str] | None,
) -> list[dict]:
    from open_webui.models.files import Files

    metadata = metadata or {}
    messages = await Chats.get_messages_map_by_chat_id(source_chat_id) or {}
    candidates: list[dict] = []
    _collect_file_entries(metadata.get('files') or [], candidates)
    for message in messages.values():
        _collect_file_entries(message, candidates)

    resolved: list[dict] = []
    seen: set[str] = set()
    for file_id in dict.fromkeys(str(item).strip() for item in (file_ids or []) if str(item).strip()):
        match = next((item for item in candidates if _matches_file_id(item, file_id)), None)
        if match is None:
            file_row = await Files.get_file_by_id(file_id)
            if file_row and file_row.user_id == user.id:
                content_type = (file_row.meta or {}).get('content_type') if file_row.meta else None
                match = {
                    'id': file_id,
                    'type': 'image' if str(content_type or '').startswith('image/') else 'file',
                    'url': file_id,
                    'content_type': content_type,
                    'name': getattr(file_row, 'filename', None),
                }
        if match is None:
            raise ValueError(f'file_id is not attached to this chat or owned by you: {file_id}')
        entry = dict(match)
        url = _entry_url(entry)
        if not url:
            raise ValueError(f'file_id has no downloadable URL: {file_id}')
        if _is_image_entry(entry):
            url = await store_image_url(
                request,
                url,
                {
                    'chat_id': source_chat_id,
                    'message_id': metadata.get('message_id'),
                    'session_id': metadata.get('session_id'),
                },
                user,
            )
            entry = _to_display_file_entry({**entry, 'type': 'image', 'url': url})
        else:
            entry = _to_display_file_entry(entry)
        key = f'{entry.get("id")}:{entry.get("url")}'
        if key not in seen:
            seen.add(key)
            resolved.append(entry)

    for raw_url in image_urls or []:
        url = str(raw_url or '').strip()
        if not url.startswith(('data:image/', 'http://', 'https://', '/api/v1/files/')):
            raise ValueError('image_urls entries must be http(s), data:image or /api/v1/files URLs')
        stored_url = await store_image_url(
            request,
            url,
            {
                'chat_id': source_chat_id,
                'message_id': metadata.get('message_id'),
                'session_id': metadata.get('session_id'),
            },
            user,
        )
        display_entry = _to_display_file_entry({'type': 'image', 'url': stored_url})
        key = f'{display_entry.get("id")}:{display_entry.get("url")}'
        if key not in seen:
            seen.add(key)
            resolved.append(display_entry)
    return resolved


async def extract_result_images(request: Any, user: UserModel, chat_id: str, message: dict | None) -> list[str]:
    urls = _collect_message_image_urls(message)
    result: list[str] = []
    for url in urls:
        stored = await store_image_url(
            request, url, {'chat_id': chat_id, 'message_id': (message or {}).get('id')}, user
        )
        if stored and stored not in result and not (stored.startswith('data:') and len(stored) > 100000):
            result.append(stored)
    return result


def ensure_identity_system_prompt(messages: list[dict], agent_meta: dict, language: str | None = None) -> list[dict]:
    identity = (agent_meta or {}).get('source_identity')
    if not identity:
        return messages
    system_content = ''
    if messages and messages[0].get('role') == 'system':
        system_content = str(messages[0].get('content') or '')
    if SOURCE_IDENTITY_MARKER in system_content:
        return messages

    from open_webui.utils.misc import add_or_update_system_message

    return add_or_update_system_message(
        _identity_prompt(identity, language=language), copy.deepcopy(messages), append=True
    )


def build_source_identity(folder: Any, source_chat: Any, source_model_id: str | None = None) -> dict:
    meta = folder.meta if isinstance(folder.meta, dict) else {}
    icon = meta.get('icon') if isinstance(meta.get('icon'), str) else None
    avatar_url = meta.get('avatar_url') if isinstance(meta.get('avatar_url'), str) else None
    models = (source_chat.chat or {}).get('models') or []
    model_id = source_model_id or (models[0] if models else None)
    return {
        'folder_id': folder.id,
        'folder_name': folder.name,
        'icon': icon,
        'profile_image_url': _icon_url(avatar_url) or _icon_url(icon),
        'source_chat_id': source_chat.id,
        'model_id': model_id,
    }


async def _get_chat(chat_id: str, user_id: str):
    chat = await Chats.get_chat_by_id(chat_id)
    if not chat or chat.user_id != user_id:
        return None
    return chat


async def get_source_context(chat_id: str, user_id: str) -> tuple[Any, Any, str] | None:
    chat = await _get_chat(chat_id, user_id)
    if not chat or not chat.folder_id:
        return None
    folder = await Folders.get_folder_by_id_and_user_id(chat.folder_id, user_id)
    if not folder:
        return None
    return chat, folder, chat.folder_id


async def can_use_subagent_v2(chat_id: str, user_id: str) -> bool:
    if not chat_id or not user_id:
        return False
    return await get_source_context(chat_id, user_id) is not None


async def _list_agents(user_id: str) -> list[SubagentV2]:
    async with get_async_db_context() as db:
        result = await db.execute(select(SubagentV2).where(SubagentV2.user_id == user_id))
        return list(result.scalars().all())


async def _get_agent(agent_id: str, user_id: str) -> SubagentV2 | None:
    async with get_async_db_context() as db:
        result = await db.execute(select(SubagentV2).where(SubagentV2.id == agent_id, SubagentV2.user_id == user_id))
        return result.scalars().first()


async def _get_session(session_id: str, user_id: str) -> SubagentV2Session | None:
    async with get_async_db_context() as db:
        result = await db.execute(
            select(SubagentV2Session).where(
                SubagentV2Session.id == session_id,
                SubagentV2Session.user_id == user_id,
            )
        )
        return result.scalars().first()


async def _update_session_status(session_id: str, status: str) -> None:
    updated_session = None
    async with get_async_db_context() as db:
        result = await db.execute(select(SubagentV2Session).where(SubagentV2Session.id == session_id))
        session = result.scalars().first()
        if session:
            session.status = status
            session.updated_at = _now()
            await db.commit()
            updated_session = SubagentV2SessionModel.model_validate(session)
    await _notify_session_folders(updated_session)


async def get_subagent_v2_tool_targets(request: Any, user: UserModel, chat_id: str | None) -> list[dict]:
    context = await get_source_context(chat_id or '', user.id)
    if not context:
        return []
    chat, _folder, source_folder_id = context
    current_token = ((chat.meta or {}).get('agent_v2') or {}).get('agent_token')
    result = []
    for agent in await _list_agents(user.id):
        allowed = source_folder_id in set(agent.allowed_folder_ids or [])
        if current_token and current_token == f'agent:{agent.id}':
            allowed = False
        result.append(
            {
                'id': agent.id,
                'name': agent.name,
                'description': agent.description or '',
                'folder_id': agent.folder_id,
                'allowed': allowed,
            }
        )
    return result


async def _validate_agent_model(request: Any, user: UserModel, agent: SubagentV2) -> str | None:
    model = request.app.state.MODELS.get(agent.model_id)
    if not model:
        return 'Target subagent model is no longer available.'
    filtered = await get_filtered_models([model], user)
    if not filtered:
        return 'You do not have access to the target subagent model.'
    folder = await Folders.get_folder_by_id_and_user_id(agent.folder_id, user.id)
    if not folder:
        return 'Target subagent Folder no longer exists.'
    return None


def _allowed_to_call(agent: SubagentV2, source_folder_id: str) -> bool:
    return source_folder_id in set(agent.allowed_folder_ids or [])


async def list_sessions_for_ai(request: Any, user_data: dict, chat_id: str, subagent_id: str) -> dict:
    context = await get_source_context(chat_id, user_data.get('id', ''))
    if not context:
        return {'error': 'Subagent sessions require a chat inside one of your Folders.'}
    user_id = user_data['id']
    agent = await _get_agent(subagent_id, user_id)
    if not agent:
        return {'error': 'Subagent not found.'}
    _chat, _folder, source_folder_id = context
    async with get_async_db_context() as db:
        result = await db.execute(
            select(SubagentV2Session)
            .where(
                SubagentV2Session.user_id == user_id,
                SubagentV2Session.source_folder_id == source_folder_id,
                SubagentV2Session.agent_id == subagent_id,
            )
            .order_by(SubagentV2Session.updated_at.desc())
            .limit(50)
        )
        sessions = list(result.scalars().all())

    items = []
    for session in sessions:
        target_chat = await Chats.get_chat_by_id(session.chat_id)
        summary = ''
        message = None
        if target_chat and target_chat.current_message_id:
            message = await Chats.get_message_by_id_and_message_id(target_chat.id, target_chat.current_message_id)
            summary = get_content_from_message(message or {}) or ''
        items.append(
            {
                'session_id': session.id,
                'chat_id': session.chat_id,
                'title': target_chat.title if target_chat else session.agent_name,
                'agent_name': session.agent_name,
                'source_chat_id': session.source_chat_id,
                'summary': summary[:240],
                'status': session_status_from_message(message, session.status),
                'created_at': session.created_at,
                'updated_at': (
                    getattr(target_chat, 'updated_at', session.updated_at) if target_chat else session.updated_at
                ),
                'can_continue': _allowed_to_call(agent, source_folder_id),
            }
        )
    return {'subagent_id': subagent_id, 'sessions': items}


def session_status_from_message(message: dict | None, fallback: str = 'active') -> str:
    if not message:
        return fallback
    if message.get('done') is False:
        from open_webui.utils.session_records import has_pending_tool_approval

        return 'waiting' if has_pending_tool_approval(message.get('output')) else 'running'
    return 'error' if message.get('error') else 'completed'


def _summary_from_message(message: dict | None) -> tuple[str, str | None]:
    message = message or {}
    summary = get_content_from_message(message) or ''
    if not summary and isinstance(message.get('output'), list):
        summary = ''.join(
            str(part.get('text', ''))
            for item in message['output']
            if isinstance(item, dict) and item.get('type') == 'message'
            for part in item.get('content') or []
            if isinstance(part, dict) and part.get('type') == 'output_text'
        )
    error = message.get('error')
    if isinstance(error, dict):
        error = error.get('content') or 'Subagent failed.'
    return summary, str(error) if error else None


def metadata_from_source(source_chat: Any) -> dict:
    meta = source_chat.meta if isinstance(source_chat.meta, dict) else {}
    return meta.get('agent_v2_runtime') or {}


async def _create_new_child_ids(
    request: Any,
    user: UserModel,
    source_chat: Any,
    source_folder: Any,
    source_model_id: str,
    agent: SubagentV2,
    prompt: str,
    title: str,
    identity: dict,
    call_chain: list[str],
    runtime_metadata: dict,
    input_files: list[dict] | None = None,
) -> dict:
    chat_id = str(uuid4())
    user_message_id = str(uuid4())
    assistant_message_id = str(uuid4())
    now = int(time.time())
    agent_meta = {
        'subagent_id': agent.id,
        'source_folder_id': source_folder.id,
        'source_chat_id': source_chat.id,
        'source_identity': identity,
        'agent_token': f'agent:{agent.id}',
        'call_chain': call_chain,
        'features': agent_feature_flags(agent),
    }
    user_message = {
        'id': user_message_id,
        'parentId': None,
        'childrenIds': [assistant_message_id],
        'role': 'user',
        'content': prompt,
        'timestamp': now,
        'models': [agent.model_id],
        'user_id': user.id,
        'user': {'id': user.id, 'name': user.name},
        'meta': {
            'agent_v2_identity': identity,
            'agent_v2_identity_verified': True,
            'agent_v2_source_chat_id': source_chat.id,
        },
    }
    if input_files:
        user_message['files'] = [_to_display_file_entry(item) for item in input_files]
    chat = await Chats.insert_new_chat(
        chat_id,
        user.id,
        ChatForm(
            folder_id=agent.folder_id,
            chat={
                'id': chat_id,
                'title': title[:80],
                'models': [agent.model_id],
                'params': {
                    'system': _identity_prompt(
                        identity, language=resolve_tool_language(extra_params={'__user__': user})
                    )
                },
                'history': {
                    'currentId': assistant_message_id,
                    'messages': {
                        user_message_id: user_message,
                        assistant_message_id: {
                            'id': assistant_message_id,
                            'parentId': user_message_id,
                            'childrenIds': [],
                            'role': 'assistant',
                            'content': '',
                            'done': False,
                            'model': agent.model_id,
                            'user_id': user.id,
                            'timestamp': now,
                        },
                    },
                },
                'messages': [{'role': 'user', 'content': prompt}],
                'timestamp': now * 1000,
            },
        ),
        internal_meta={
            'internal': True,
            'type': 'subagent',
            'parent_chat_id': source_chat.id,
            'parent_message_id': source_chat.current_message_id,
            'delegation_id': f'agent-v2-{uuid4().hex[:12]}',
            'agent_v2': agent_meta,
        },
    )
    if not chat:
        raise RuntimeError('Failed to create subagent chat')

    session_id = str(uuid4())
    async with get_async_db_context() as db:
        db.add(
            SubagentV2Session(
                id=session_id,
                user_id=user.id,
                agent_id=agent.id,
                agent_name=agent.name,
                chat_id=chat_id,
                source_folder_id=source_folder.id,
                source_folder_name=source_folder.name,
                source_folder_icon=identity.get('icon'),
                source_chat_id=source_chat.id,
                source_model_id=source_model_id,
                target_folder_id=agent.folder_id,
                call_chain=call_chain,
                status='running',
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
    await _emit_sidebar_refresh(user.id, agent.folder_id, chat_id)
    await _emit_sidebar_refresh(user.id, source_folder.id, chat_id)

    return {
        'session_id': session_id,
        'chat_id': chat_id,
        'assistant_message_id': assistant_message_id,
        'user_message': user_message,
        'parent_id': None,
        'history': [{'role': 'user', 'content': _user_content_for_model(prompt, input_files)}],
        'input_files': input_files or [],
        'identity': identity,
        'call_chain': call_chain,
        'delegation_id': (chat.meta or {}).get('delegation_id'),
        'runtime_metadata': runtime_metadata,
    }


async def _prepare_continuation(
    session: SubagentV2Session,
    target_chat: Any,
    user: UserModel,
    task: str,
    model_id: str,
    identity: dict,
    call_chain: list[str],
    runtime_metadata: dict,
    redis=None,
    agent_features: dict | None = None,
    input_files: list[dict] | None = None,
) -> dict:
    from open_webui.runs import has_active_runs

    if await has_active_runs(redis, session.chat_id):
        raise ValueError('Subagent session is already running. Wait for the current turn to finish.')
    async with Chats._chat_transaction(session.chat_id) as (db_session, chat):
        if not chat or chat.user_id != user.id:
            raise ValueError('Subagent chat no longer exists.')
        messages = await ChatMessages.get_messages_map_by_chat_id(session.chat_id, db=db_session) or {}
        current = messages.get(chat.current_message_id) or {}
        if current.get('role') == 'assistant' and current.get('done') is False:
            raise ValueError('Subagent session is already running or waiting for input. Wait for the current turn.')

        parent_id = chat.current_message_id
        branch = get_message_list(messages, parent_id) if parent_id else []
        history = [
            _model_history_item(item)
            for item in branch
            if item.get('role') in ('user', 'assistant') and (item.get('content') or item.get('files'))
        ]
        user_message_id = str(uuid4())
        assistant_message_id = str(uuid4())
        now = int(time.time())
        user_message = {
            'id': user_message_id,
            'parentId': parent_id,
            'childrenIds': [assistant_message_id],
            'role': 'user',
            'content': task,
            'timestamp': now,
            'models': [model_id],
            'user_id': user.id,
            'user': {'id': user.id, 'name': user.name},
            'meta': {
                'agent_v2_identity': identity,
                'agent_v2_identity_verified': True,
                'agent_v2_source_chat_id': identity.get('source_chat_id'),
            },
        }
        if input_files:
            user_message['files'] = [_to_display_file_entry(item) for item in input_files]
        assistant_message = {
            'id': assistant_message_id,
            'parentId': user_message_id,
            'childrenIds': [],
            'role': 'assistant',
            'content': '',
            'done': False,
            'model': model_id,
            'user_id': user.id,
            'timestamp': now,
        }
        if parent_id in messages:
            parent_message = messages[parent_id]
            children = list(parent_message.get('childrenIds') or [])
            if user_message_id not in children:
                parent_message['childrenIds'] = [*children, user_message_id]
            await ChatMessages.upsert_message(parent_id, session.chat_id, chat.user_id, parent_message, db=db_session)
        await ChatMessages.upsert_message(user_message_id, session.chat_id, user.id, user_message, db=db_session)
        await ChatMessages.upsert_message(
            assistant_message_id, session.chat_id, user.id, assistant_message, db=db_session
        )
        chat.current_message_id = assistant_message_id
        chat.updated_at = now

        chat_meta = dict(chat.meta or {})
        agent_meta = {
            **(chat_meta.get('agent_v2') or {}),
            'call_chain': list(call_chain),
            'features': agent_features or {},
        }
        chat_meta['agent_v2'] = agent_meta
        await db_session.execute(
            sql_update(Chat).where(Chat.id == session.chat_id, Chat.user_id == user.id).values(meta=chat_meta)
        )
        await db_session.execute(
            sql_update(SubagentV2Session)
            .where(SubagentV2Session.id == session.id, SubagentV2Session.user_id == user.id)
            .values(status='running', call_chain=list(call_chain), updated_at=now)
        )

    return {
        'session_id': session.id,
        'chat_id': session.chat_id,
        'assistant_message_id': assistant_message_id,
        'user_message': user_message,
        'parent_id': parent_id,
        'history': [*history, {'role': 'user', 'content': _user_content_for_model(task, input_files)}],
        'input_files': input_files or [],
        'identity': identity,
        'call_chain': call_chain,
        'runtime_metadata': runtime_metadata,
    }


async def _execute_turn(  # noqa: C901 - completion, approval and image result handling
    request: Any,
    user: UserModel,
    agent: SubagentV2,
    turn: dict,
    parent_metadata: dict,
) -> dict:
    chat_id = turn['chat_id']
    assistant_message_id = turn['assistant_message_id']
    model_id = agent.model_id
    runtime_metadata = turn.get('runtime_metadata') or parent_metadata
    run = {
        'model_id': model_id,
        'session_id': f'agent-v2:{chat_id}',
        'tool_ids': copy.deepcopy(runtime_metadata.get('tool_ids') or []),
        'skill_ids': copy.deepcopy(runtime_metadata.get('skill_ids') or []),
        'chat_context': copy.deepcopy(runtime_metadata.get('chat_context') or {}),
        'filter_ids': copy.deepcopy(runtime_metadata.get('filter_ids') or []),
        'machine_id': runtime_metadata.get('machine_id'),
        'features': {
            **copy.deepcopy(runtime_metadata.get('features') or {}),
            **agent_feature_flags(agent),
        },
        'files': copy.deepcopy(runtime_metadata.get('files') or []),
        'variables': copy.deepcopy(runtime_metadata.get('variables') or {}),
        'folder_id': agent.folder_id,
    }
    for file_item in turn.get('input_files') or []:
        if file_item not in run['files']:
            run['files'].append(file_item)
    try:
        child_request = await _build_request(request, user.id, internal=True)
        child_request.state.subagent = True
        child_request.state.subagent_v2_features = agent_feature_flags(agent)
        child_request.state.chat_context = run['chat_context']
        form_data = {
            'model': model_id,
            'params': {
                'system': _identity_prompt(
                    turn['identity'], language=resolve_tool_language(extra_params={'__user__': user})
                )
            },
            'messages': turn['history'],
            'stream': True,
            'chat_id': chat_id,
            'id': assistant_message_id,
            'parent_id': turn['user_message'].get('parentId'),
            'user_message': turn['user_message'],
            'session_id': run['session_id'],
            'background_tasks': {},
            'tool_ids': run['tool_ids'],
            'skill_ids': run['skill_ids'],
            'filter_ids': run['filter_ids'],
            'features': run['features'],
            'files': run['files'],
            'variables': run['variables'],
            'folder_id': agent.folder_id,
        }
        if run['machine_id']:
            form_data['machine_id'] = run['machine_id']
        await request.app.state.CHAT_COMPLETION_HANDLER(child_request, form_data, user=user)

        from open_webui.utils.session_records import has_pending_tool_approval

        deadline = time.time() + EXECUTION_TIMEOUT_SECONDS
        approval_pending = False
        message = None
        while time.time() < deadline:
            message = await Chats.get_message_by_id_and_message_id(chat_id, assistant_message_id)
            if not message or message.get('done') is not False:
                break
            if has_pending_tool_approval(message.get('output')):
                approval_pending = True
                break
            await asyncio.sleep(1)
        else:
            raise TimeoutError('Subagent execution timed out.')

        if not message:
            await _update_session_status(turn['session_id'], 'error')
            return {
                'status': 'error',
                'summary': '',
                'error': 'Subagent chat or completion message no longer exists.',
                'session_id': turn['session_id'],
                'chat_id': chat_id,
            }

        summary, error = _summary_from_message(message)
        result_images = await extract_result_images(request, user, chat_id, message)
        if approval_pending:
            await _update_session_status(turn['session_id'], 'waiting')
            return {
                'status': 'waiting',
                'summary': summary,
                'images': result_images,
                'error': 'Subagent is waiting for tool approval in its own chat.',
                'session_id': turn['session_id'],
                'chat_id': chat_id,
            }
        status = 'error' if error else ('cancelled' if not message.get('done') and not summary else 'completed')
        await _update_session_status(turn['session_id'], status)
        return {
            'status': status,
            'summary': summary,
            'images': result_images,
            'error': error,
            'session_id': turn['session_id'],
            'chat_id': chat_id,
        }
    except asyncio.CancelledError:
        await Chats.upsert_message_to_chat_by_id_and_message_id(
            chat_id, assistant_message_id, {'done': True, 'error': {'content': 'Subagent cancelled.'}}
        )
        await _update_session_status(turn['session_id'], 'cancelled')
        raise
    except Exception as exc:
        await Chats.upsert_message_to_chat_by_id_and_message_id(
            chat_id, assistant_message_id, {'done': True, 'error': {'content': str(exc)}}
        )
        await _update_session_status(turn['session_id'], 'error')
        return {
            'status': 'error',
            'summary': '',
            'error': str(exc),
            'session_id': turn['session_id'],
            'chat_id': chat_id,
        }


def _format_result(result: dict, language: str | None = None) -> str:
    from open_webui.utils.prompt_i18n import pick_text

    image_section = _image_markdown_section(result.get('images'), language=language)
    fallback_text = (
        pick_text('图片已生成如下。', '圖片已產生如下。', 'Images generated below.', language=language)
        if result.get('images')
        else pick_text(
            '子代理未产生任何输出。', '子代理未產生任何輸出。', 'Subagent produced no output.', language=language
        )
    )
    id_lines = (
        f'{pick_text("会话 ID", "工作階段 ID", "Session ID", language=language)}: {result["session_id"]}\n'
        f'{pick_text("子代理对话", "子代理對話", "Subagent chat", language=language)}: {result["chat_id"]}'
    )
    if result['status'] == 'waiting':
        waiting_hint = pick_text(
            '子代理会话正在等待人工工具审批。不要把它当作最终答复，也不要自动重试；请让用户在子代理对话中处理审批。\n',
            '子代理工作階段正在等待人工工具審批。不要把它當作最終答覆，也不要自動重試；請讓使用者在子代理對話中處理審批。\n',
            'Subagent session is waiting for human tool approval. Do not treat this as a final answer '
            'or retry automatically; ask the user to handle the approval in the subagent chat.\n',
            language=language,
        )
        return f'{waiting_hint}{id_lines}\n{result.get("summary") or ""}{image_section}'
    if result['status'] == 'completed':
        return f'{id_lines}\n\n{result.get("summary") or fallback_text}{image_section}'
    partial = (
        f'\n{pick_text("部分输出：", "部分輸出：", "Partial output:", language=language)}\n{result["summary"]}'
        if result.get('summary')
        else ''
    )
    err_label = pick_text('错误', '錯誤', 'Error', language=language)
    return f'{err_label}: {result.get("error") or result["status"]}\n{id_lines}{partial}{image_section}'


async def communicate(  # noqa: C901 - validation, new/continue and background orchestration
    request: Any,
    user_data: dict,
    source_chat_id: str,
    subagent_id: str,
    task: str,
    *,
    context: str = '',
    session_id: str | None = None,
    title: str = '',
    background: bool = False,
    source_message_id: str | None = None,
    metadata: dict | None = None,
    file_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
) -> str:
    task = (task or '').strip()
    if not task:
        return 'Error: task must not be empty.'
    user_id = user_data.get('id')
    if not user_id:
        return 'Error: user context is required.'
    user = UserModel(**user_data)
    source = await get_source_context(source_chat_id, user_id)
    if not source:
        return 'Error: the calling chat must be saved inside one of your Folders.'
    source_chat, source_folder, source_folder_id = source
    agent = await _get_agent(subagent_id, user_id)
    if not agent:
        return 'Error: subagent not found.'
    if not _allowed_to_call(agent, source_folder_id):
        return 'Error: this subagent does not allow communication from your Folder.'
    model_error = await _validate_agent_model(request, user, agent)
    if model_error:
        return f'Error: {model_error}'

    parent_agent_meta = (source_chat.meta or {}).get('agent_v2') or {}
    current_token = parent_agent_meta.get('agent_token') or f'group:{source_folder_id}'
    if current_token == f'agent:{agent.id}':
        return 'Error: a subagent cannot call itself.'
    call_chain = list(parent_agent_meta.get('call_chain') or [])
    if f'agent:{agent.id}' in call_chain:
        return 'Error: cyclic subagent calls are not allowed.'
    if len(call_chain) >= MAX_CALL_DEPTH:
        return f'Error: subagent call depth limit ({MAX_CALL_DEPTH}) reached.'
    call_chain.append(current_token)

    source_runtime = dict(metadata or {})
    source_model_id = source_runtime.get('model_id')
    identity = build_source_identity(source_folder, source_chat, source_model_id)
    run_source = {
        **source_runtime,
        'model_id': source_model_id or ((source_chat.chat or {}).get('models') or [agent.model_id])[0],
        'tool_ids': source_runtime.get('tool_ids') or [],
        'features': source_runtime.get('features') or {},
    }

    turn = None
    try:
        input_files = (
            await resolve_input_files(request, user, source_chat_id, source_runtime, file_ids, image_urls)
            if (file_ids or image_urls)
            else []
        )
        if not session_id:
            context_heading = pick_text(
                '## 上下文', '## 上下文', '## Context', language=resolve_tool_language(extra_params={'__user__': user})
            )
            prompt = f'{task}\n\n{context_heading}\n{context}' if context.strip() else task
            short_title = ' '.join((title or '').split() or task.split())[:80]
            turn = await _create_new_child_ids(
                request,
                user,
                source_chat,
                source_folder,
                identity.get('model_id') or '',
                agent,
                prompt,
                short_title,
                identity,
                call_chain,
                source_runtime,
                input_files=input_files,
            )
        else:
            session = await _get_session(session_id, user_id)
            if not session:
                return 'Error: session not found.'
            if session.agent_id != agent.id or session.source_folder_id != source_folder_id:
                return 'Error: session does not belong to this Folder and target subagent.'
            current_agent = await _get_agent(agent.id, user_id)
            if not current_agent or not _allowed_to_call(current_agent, source_folder_id):
                return 'Error: this subagent no longer allows communication from your Folder.'
            target_chat = await Chats.get_chat_by_id(session.chat_id)
            if not target_chat or target_chat.user_id != user_id:
                return 'Error: target session chat not found.'
            turn = await _prepare_continuation(
                session,
                target_chat,
                user,
                task,
                agent.model_id,
                identity,
                call_chain,
                source_runtime,
                redis=getattr(request.app.state, 'redis', None),
                agent_features=agent_feature_flags(agent),
                input_files=input_files,
            )
    except Exception as exc:
        return f'Error: session is busy or could not be prepared: {exc}'

    async def operation() -> dict:
        try:
            await _emit_children(source_chat_id, user.id)
            return await _execute_turn(request, user, agent, turn, run_source)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await _update_session_status(turn['session_id'], 'error')
            return {
                'status': 'error',
                'summary': '',
                'error': str(exc),
                'session_id': turn['session_id'],
                'chat_id': turn['chat_id'],
            }

    async def run_background() -> dict:
        cancelled = False
        try:
            result = await operation()
        except asyncio.CancelledError:
            cancelled = True
            result = {
                'status': 'cancelled',
                'summary': '',
                'error': 'cancelled',
                'session_id': turn['session_id'],
                'chat_id': turn['chat_id'],
            }
        comm_lang = resolve_tool_language(extra_params={'__user__': user})
        header = (
            pick_text('子代理 V2 待审批', '子代理 V2 待審批', 'SUBAGENT V2 APPROVAL REQUIRED', language=comm_lang)
            if result['status'] == 'waiting'
            else pick_text('子代理 V2 已完成', '子代理 V2 已完成', 'SUBAGENT V2 COMPLETE', language=comm_lang)
        )
        report = (
            f'[{header} - {agent.name}]\n'
            f'{pick_text("会话 ID", "工作階段 ID", "Session ID", language=comm_lang)}: {result["session_id"]}\n'
            f'{pick_text("子代理对话", "子代理對話", "Subagent chat", language=comm_lang)}: {result["chat_id"]}\n'
            f'{pick_text("状态", "狀態", "Status", language=comm_lang)}: {result["status"]}\n\n'
        )
        if result.get('summary'):
            report += f'{result["summary"]}\n'
        if result.get('error'):
            note_label = pick_text('注意', '注意', 'Note', language=comm_lang)
            report += f'{note_label}: {result["error"]}\n'
        report += _image_markdown_section(result.get('images'), language=comm_lang)
        if result['status'] == 'waiting':
            report += pick_text(
                '这不是最终答复。请让用户在子代理对话中处理工具审批；不要自动重试，也不要把任务报告为已完成。\n',
                '這不是最終答覆。請讓使用者在子代理對話中處理工具審批；不要自動重試，也不要把任務回報為已完成。\n',
                'This is not a final answer. Ask the user to handle tool approval in the subagent chat; '
                'do not retry automatically or report the task as finished.\n',
                language=comm_lang,
            )
        await insert_internal_message(
            request,
            user,
            source_chat_id,
            source_message_id,
            report,
            {
                'type': 'subagent',
                'delegation_id': f'agent-v2-report-{uuid4().hex[:8]}',
                'subagent_chat_id': result['chat_id'],
            },
            run_source,
        )
        if cancelled:
            raise asyncio.CancelledError
        return result

    try:
        if background:
            await create_run(
                getattr(request.app.state, 'redis', None),
                run_background(),
                id=turn['chat_id'],
                run_id=f'agent-v2-{uuid4().hex}',
            )
            return JSONCodec.dumps(
                {
                    'status': 'dispatched',
                    'session_id': turn['session_id'],
                    'subagent_chat_id': turn['chat_id'],
                    'note': pick_text(
                        '报告会自动发回到本对话，不要轮询该会话。',
                        '報告會自動回傳到本對話，不要輪詢該工作階段。',
                        'The report will arrive in this chat. Do not poll the session.',
                        language=resolve_tool_language(extra_params={'__user__': user}),
                    ),
                },
                ensure_ascii=False,
            )
        _run_id, child_task = await create_run(
            getattr(request.app.state, 'redis', None),
            operation(),
            id=turn['chat_id'],
            run_id=f'agent-v2-{uuid4().hex}',
        )
        result = await child_task
        return _format_result(result, language=resolve_tool_language(extra_params={'__user__': user}))
    except asyncio.CancelledError:
        if asyncio.current_task() and asyncio.current_task().cancelling():
            raise
        return pick_text(
            '错误：子代理会话已取消。',
            '錯誤：子代理工作階段已取消。',
            'Error: subagent session was cancelled.',
            language=resolve_tool_language(extra_params={'__user__': user}),
        )
    except Exception as exc:
        await _update_session_status(turn['session_id'], 'error')
        return pick_text(
            f'错误：子代理执行失败：{exc}',
            f'錯誤：子代理執行失敗：{exc}',
            f'Error: subagent execution failed: {exc}',
            language=resolve_tool_language(extra_params={'__user__': user}),
        )


async def get_source_shared_chat_query(user_id: str, source_folder_ids: list[str], db=None):
    """SQL query returning mutually visible session chat IDs without materializing large ID lists."""
    if not source_folder_ids:
        return select(SubagentV2Session.chat_id).where(_sa_false())
    async with get_async_db_context(db) as session:
        agent_result = await session.execute(select(SubagentV2).where(SubagentV2.user_id == user_id))
        agents = list(agent_result.scalars().all())

    def group_allows(source: str, target: str) -> bool:
        return any(agent.folder_id == source and target in (agent.allowed_folder_ids or []) for agent in agents)

    pairs = {
        (source, target)
        for source in set(source_folder_ids)
        for target in {agent.folder_id for agent in agents}
        if source != target and group_allows(source, target) and group_allows(target, source)
    }
    if not pairs:
        return select(SubagentV2Session.chat_id).where(_sa_false())
    pair_conditions = [
        and_(
            SubagentV2Session.source_folder_id == source,
            SubagentV2Session.target_folder_id == target,
        )
        for source, target in pairs
    ]
    return select(SubagentV2Session.chat_id).where(
        SubagentV2Session.user_id == user_id,
        SubagentV2Session.source_folder_id.in_(set(source_folder_ids)),
        or_(*pair_conditions),
    )


async def get_source_shared_chat_ids(user_id: str, source_folder_ids: list[str], db=None) -> list[str]:
    """Chat IDs from other Folders that are mutually allowed to appear in the requested Folders."""
    query = await get_source_shared_chat_query(user_id, source_folder_ids, db=db)
    async with get_async_db_context(db) as session:
        result = await session.execute(query)
        return list(dict.fromkeys(result.scalars().all()))


async def authorize_user_continuation(chat: Any, user_id: str) -> bool:
    """A user may only continue a V2 child while its source group is still allowed."""
    agent_meta = (chat.meta or {}).get('agent_v2') if chat else None
    if not agent_meta:
        return True
    if chat.user_id != user_id:
        return False
    source_folder_id = agent_meta.get('source_folder_id')
    async with get_async_db_context() as db:
        result = await db.execute(
            select(SubagentV2).where(
                SubagentV2.id == agent_meta.get('subagent_id'),
                SubagentV2.user_id == user_id,
            )
        )
        agent = result.scalars().first()
    if not agent:
        return False
    # Compare against the current target subagent's allowed Folder list.
    return source_folder_id in set(agent.allowed_folder_ids or [])


async def prepare_chat_turn_user_message(
    chat: Any,
    user_message: dict,
    server_internal: bool = False,
    user_id: str | None = None,
) -> dict:
    """Authorize and sanitize a browser or internal continuation before it reaches message persistence."""
    from fastapi import HTTPException

    user_message = user_message or {}
    requesting_user_id = user_id or chat.user_id
    is_internal = bool(server_internal)
    if (chat.meta or {}).get('agent_v2') and not is_internal:
        if not await authorize_user_continuation(chat, requesting_user_id):
            raise HTTPException(
                status_code=403,
                detail='The source Folder is no longer allowed to communicate with this subagent.',
            )
    cleaned = prepare_user_message_identity(chat, user_message)
    if (chat.meta or {}).get('agent_v2') and not is_internal:
        async with get_async_db_context() as db:
            await db.execute(
                sql_update(SubagentV2Session)
                .where(SubagentV2Session.chat_id == chat.id, SubagentV2Session.user_id == chat.user_id)
                .values(status='running', updated_at=_now())
            )
            await db.commit()
    if not is_internal and 'internal' in (cleaned.get('meta') or {}):
        cleaned = {
            **cleaned,
            'meta': {key: value for key, value in (cleaned.get('meta') or {}).items() if key != 'internal'},
        }
    return cleaned
