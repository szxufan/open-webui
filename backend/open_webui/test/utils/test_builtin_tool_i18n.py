"""Chinese localization of built-in tool descriptions for native function calling."""

import json

import pytest

from open_webui.models.users import UserModel, UserSettings
from open_webui.tools import builtin as builtin_mod
from open_webui.tools import subagent_v2 as subagent_v2_tools
from open_webui.tools.builtin_i18n import (
    normalize_tool_language,
    resolve_tool_language,
    translate_tool_spec,
)
from open_webui.tools.subagent_v2 import communicate_with_subagent, list_subagent_sessions
from open_webui.tools.visualizations import DEFAULT_VISUALIZATION_PROMPT_TEMPLATE
from open_webui.utils import tool_search
from open_webui.utils.tools import (
    _build_builtin_tools,
    get_builtin_tool_spec,
)

TOOL_NAMES = (
    'ask_user',
    'communicate_with_subagent',
    'create_skill',
    'delegate_task',
    'display_file',
    'execute_code',
    'fetch_url',
    'generate_image',
    'generate_video',
    'get_current_timestamp',
    'grep_chat_files',
    'grep_knowledge_files',
    'grep_skill_files',
    'kb_exec',
    'list_automations',
    'list_calendars',
    'list_chat_files',
    'list_knowledge',
    'list_memories',
    'list_memory_paths',
    'list_subagent_sessions',
    'manage_artifact',
    'manage_automation',
    'manage_calendar_event',
    'manage_canvas',
    'manage_model',
    'manage_note',
    'manage_task',
    'manage_tool',
    'notify',
    'query_chat_files',
    'query_knowledge_bases',
    'query_knowledge_files',
    'read_memory_path',
    'read_skill_file',
    'render_visualization',
    'run_program',
    'search_artifacts',
    'search_calendar_events',
    'search_canvases',
    'search_channel_messages',
    'search_channels',
    'search_chats',
    'search_knowledge_bases',
    'search_knowledge_files',
    'search_memories',
    'search_notes',
    'search_tasks',
    'search_tools',
    'search_users',
    'search_web',
    'send_message',
    'timer',
    'update_memory',
    'update_skill_files',
    'view_channel_message',
    'view_chat',
    'view_file',
    'view_skill',
    'write_todos',
)


def _tool_func(name):
    for module in (builtin_mod, subagent_v2_tools):
        fn = getattr(module, name, None)
        if fn is not None:
            return fn
    raise AssertionError(f'Unknown tool function {name}')


def _collect_descriptions(node):
    found = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'description' and isinstance(value, str):
                found.add(value)
            else:
                found |= _collect_descriptions(value)
    elif isinstance(node, list):
        for item in node:
            found |= _collect_descriptions(item)
    return found


def _user_dict(language=None):
    settings = {'ui': {'language': language}} if language else {}
    return {
        'id': 'u1',
        'email': 'tester@example.com',
        'name': 'Tester',
        'role': 'admin',
        'last_active_at': 0,
        'updated_at': 0,
        'created_at': 0,
        'settings': settings,
    }


@pytest.mark.parametrize(
    'raw,expected',
    [
        ('zh-CN', 'zh-CN'),
        ('zh', 'zh-CN'),
        ('zh_Hans', 'zh-CN'),
        ('zh-SG', 'zh-CN'),
        ('zh-TW', 'zh-TW'),
        ('zh-HK', 'zh-TW'),
        ('zh-Hant-TW', 'zh-TW'),
        ('en-US', None),
        ('ja', None),
        (None, None),
        ('', None),
    ],
)
def test_normalize_tool_language(raw, expected):
    assert normalize_tool_language(raw) == expected


def test_resolve_tool_language_priority_and_fallback():
    # Per-request metadata language wins over persisted user settings (en-US UI + stale zh-CN setting).
    extra = {
        '__metadata__': {'language': 'en-US'},
        '__user__': _user_dict('zh-CN'),
    }
    assert resolve_tool_language(extra) == 'en-US'

    # Without request metadata, persisted ui.language is used (covers subagents and background runs).
    extra_no_meta = {'__metadata__': {}, '__user__': _user_dict('zh-CN')}
    assert resolve_tool_language(extra_no_meta) == 'zh-CN'

    # Explicit metadata argument takes precedence over extra_params __metadata__ fallback.
    assert resolve_tool_language(extra, metadata={'language': 'zh-TW'}) == 'zh-TW'

    # UserSettings pydantic object is also supported.
    model = UserModel(**_user_dict('zh-TW'))
    assert resolve_tool_language({'__user__': model.model_dump()}) == 'zh-TW'
    assert isinstance(model.settings, UserSettings)

    assert resolve_tool_language({'__user__': {'settings': {'ui': {}}}}) is None
    assert resolve_tool_language(None) is None


@pytest.mark.parametrize('lang', ['zh-CN', 'zh-TW'])
def test_all_builtin_tool_specs_translate_completely(lang):
    for name in TOOL_NAMES:
        fn = _tool_func(name)
        spec = get_builtin_tool_spec(fn)
        if name == 'render_visualization':
            spec['description'] = DEFAULT_VISUALIZATION_PROMPT_TEMPLATE

        original_descs = _collect_descriptions(spec)
        translated = translate_tool_spec(spec, lang)
        translated_descs = _collect_descriptions(translated)

        assert not (translated_descs & original_descs), (
            f'{name} has untranslated descriptions for {lang}: {translated_descs & original_descs}'
        )
        # Tool names, parameter names and required lists must never change.
        assert translated['name'] == name
        assert set(translated['parameters']['properties'].keys()) == set(
            get_builtin_tool_spec(fn)['parameters']['properties'].keys()
        )
        assert translated['parameters'].get('required') == get_builtin_tool_spec(fn)['parameters'].get('required')


@pytest.mark.asyncio
async def test_build_builtin_tools_localizes_dynamic_suffixes_and_preserves_enums(monkeypatch):
    async def fake_subagent_models(*args, **kwargs):
        return [{'id': 'sub-a', 'name': 'Sub A'}]

    async def fake_targets(*args, **kwargs):
        return [
            {'id': 'sa-1', 'name': 'Alpha', 'allowed': True},
            {'id': 'sa-2', 'name': 'ForbiddenBeta', 'allowed': False},
        ]

    monkeypatch.setattr('open_webui.utils.subagents.get_subagent_models', fake_subagent_models)
    monkeypatch.setattr('open_webui.utils.subagent_v2.get_subagent_v2_tool_targets', fake_targets)

    funcs = [
        builtin_mod.search_web,
        builtin_mod.ask_user,
        builtin_mod.delegate_task,
        communicate_with_subagent,
        list_subagent_sessions,
        builtin_mod.manage_note,
        builtin_mod.render_visualization,
    ]
    extra_params = {
        '__metadata__': {'language': 'zh-CN', 'chat_id': 'chat-1'},
        '__user__': _user_dict(),
        '__chat_id__': 'chat-1',
    }
    config = {
        'images.edit.enable': True,
        'image_generation.enable': True,
        'chat.visualizations.prompt_template': '',
    }

    result = await _build_builtin_tools(None, extra_params, funcs, config, {'id': 'm1'})

    web = result['search_web']['spec']
    assert web['description'].startswith('在公开网络上搜索信息')
    assert web['parameters']['properties']['query']['description'] == '要查找的搜索关键词'
    assert web['parameters']['required'] == ['query']

    # Nested model descriptions are translated too.
    ask = result['ask_user']['spec']
    opt_label = ask['parameters']['properties']['questions']['items']['properties']['options']['items']['properties'][
        'label'
    ]
    assert opt_label['description'] == '显示为按钮的简短选项文本。'

    # delegate_task: enum + translated base description + Chinese suffix.
    dt = result['delegate_task']['spec']
    assert dt['parameters']['properties']['model_id']['enum'] == ['sub-a']
    assert dt['description'].startswith('使用当前工具将专注的工作委派给并行的子代理')
    assert '可用模型：' in dt['description']
    assert 'Available models:' not in dt['description']
    assert 'Delegate focused work' not in dt['description']
    assert dt['parameters']['properties']['task']['description'] == '子代理要完成的具体任务'

    # Subagent V2: subagent_id enum keeps English tool id values; description suffix is Chinese.
    comm = result['communicate_with_subagent']['spec']
    assert comm['parameters']['properties']['subagent_id']['enum'] == ['sa-1', 'sa-2']
    assert comm['description'].startswith('创建或继续与用户配置的某个子代理')
    assert '可通信目标：' in comm['description']
    assert 'Alpha' in comm['description']
    assert 'ForbiddenBeta' not in comm['description']
    assert result['list_subagent_sessions']['spec']['parameters']['properties']['subagent_id']['enum'] == [
        'sa-1',
        'sa-2',
    ]

    # manage_note view-only restriction still applies after translation.
    note = result['manage_note']['spec']
    assert note['parameters']['properties']['method']['enum'] == ['view']
    assert note['description'].startswith('查看、创建或更新笔记')

    # Visualization default template is Chinese while keeping JS/CSS identifiers intact.
    vis = result['render_visualization']['spec']
    assert vis['description'].startswith('在对话中内联渲染交互式图表')
    assert 'libraries=["chartjs"]' in vis['description']
    assert 'addEventListener' in vis['description']


@pytest.mark.asyncio
async def test_build_builtin_tools_english_request_keeps_english(monkeypatch):
    async def fake_subagent_models(*args, **kwargs):
        return [{'id': 'sub-a'}]

    async def fake_targets(*args, **kwargs):
        return [{'id': 'sa-1', 'allowed': True}]

    monkeypatch.setattr('open_webui.utils.subagents.get_subagent_models', fake_subagent_models)
    monkeypatch.setattr('open_webui.utils.subagent_v2.get_subagent_v2_tool_targets', fake_targets)

    extra_params = {
        '__metadata__': {'language': 'en-US'},
        '__user__': _user_dict('zh-CN'),  # stale persisted zh-CN overridden by request's en-US
    }
    config = {'chat.visualizations.prompt_template': ''}
    result = await _build_builtin_tools(
        None,
        extra_params,
        [
            builtin_mod.search_web,
            builtin_mod.delegate_task,
            communicate_with_subagent,
            builtin_mod.render_visualization,
        ],
        config,
        {'id': 'm1'},
    )

    assert result['search_web']['spec'] == get_builtin_tool_spec(builtin_mod.search_web)
    assert 'Available models:' in result['delegate_task']['spec']['description']
    assert 'Callable targets:' in result['communicate_with_subagent']['spec']['description']
    assert result['render_visualization']['spec']['description'] == DEFAULT_VISUALIZATION_PROMPT_TEMPLATE


@pytest.mark.asyncio
async def test_build_builtin_tools_uses_persisted_ui_language_without_request_language():
    extra_params = {'__metadata__': {}, '__user__': _user_dict('zh-CN')}
    result = await _build_builtin_tools(None, extra_params, [builtin_mod.search_web], {}, {'id': 'm1'})
    assert result['search_web']['spec']['description'].startswith('在公开网络上搜索信息')

    # Custom admin visualization prompt is not overwritten by built-in translation.
    custom_cfg = {'chat.visualizations.prompt_template': 'Custom admin visualization prompt'}
    result = await _build_builtin_tools(
        None, extra_params, [builtin_mod.render_visualization], custom_cfg, {'id': 'm1'}
    )
    assert result['render_visualization']['spec']['description'] == 'Custom admin visualization prompt'


def test_play_animation_prefix_translated_and_gesture_enum_kept():
    from open_webui.utils.voice_avatar import avatar_animation_tools

    spec = avatar_animation_tools([{'name': 'wave', 'description': 'Wave hello'}])[0]
    spec.pop('type')
    original_desc = spec['description']
    translate_tool_spec(spec, 'zh-CN')

    expected_suffix = json.dumps([{'name': 'wave', 'description': 'Wave hello'}], ensure_ascii=False)
    assert spec['description'].startswith('执行一个已配置的手势。')
    assert spec['description'].endswith(expected_suffix)
    assert spec['parameters']['properties']['name']['enum'] == ['wave']
    assert 'Wave hello' in original_desc


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'language,expected_marker,expected_label',
    [
        ('zh-CN', '不要直接调用延迟加载的工具', '延迟加载的工具：'),
        ('zh-TW', '不要直接呼叫延遲載入的工具', '延遲載入的工具：'),
    ],
)
async def test_apply_tool_search_localizes_discovery_tools_and_manifest(
    monkeypatch, language, expected_marker, expected_label
):
    async def fake_config():
        return {
            'defer_threshold': 10,
            'always_loaded': [],
            'defer_builtin_tools': True,
            'list_tools': True,
        }

    monkeypatch.setattr(tool_search, 'get_tool_search_config', fake_config)

    tools_dict = {
        'search_web': {
            'type': 'builtin',
            'callable': None,
            'spec': translate_tool_spec(get_builtin_tool_spec(builtin_mod.search_web), language),
        }
    }
    form_data = {'messages': [{'role': 'user', 'content': 'hello'}]}
    metadata = {'language': language}

    deferred = await tool_search.apply_tool_search(
        form_data, metadata, tools_dict, extra_params={'__user__': _user_dict(language)}
    )
    assert deferred == {'search_web'}

    st_spec = tools_dict['search_tools']['spec']
    ct_spec = tools_dict['call_tool']['spec']
    assert st_spec['name'] == 'search_tools'
    assert ct_spec['name'] == 'call_tool'
    assert st_spec['parameters']['properties']['query']['type'] == 'string'
    assert ct_spec['parameters']['properties']['calls']['items']['properties']['tool_name']['type'] == 'string'

    system_contents = '\n'.join(m['content'] for m in form_data['messages'] if m.get('role') == 'system')
    assert '<available_tools>' in system_contents
    assert expected_marker in system_contents
    assert expected_label in system_contents
    assert '- search_web:' in system_contents
