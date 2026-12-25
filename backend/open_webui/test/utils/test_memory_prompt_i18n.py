"""Chinese localization of non-tool memory prompts (recall section titles and review prompt)."""

from types import SimpleNamespace

import pytest

from open_webui.utils import memory as memory_utils


def _policy():
    folder = SimpleNamespace(id='f1', name='Work')
    return SimpleNamespace(folders=[(folder, None)])


def _user_dict(language=None):
    return {
        'id': 'u1',
        'settings': {'ui': {'language': language}} if language else {},
    }


def _sections():
    return {
        'account': ['a'],
        'chat': ['c'],
        'context': ['ctx'],
        'neighborhood': ['n'],
        memory_utils.folder_memory_target('f1'): ['fl'],
    }


@pytest.mark.parametrize(
    'lang,expected_account,expected_folder',
    [
        ('zh-CN', '用户记忆', '分组记忆：Work'),
        ('zh-TW', '使用者記憶', '資料夾記憶：Work'),
        (None, 'User Memory', 'Folder Memory: Work'),
        ('en-US', 'User Memory', 'Folder Memory: Work'),
    ],
)
def test_render_recall_titles_language(lang, expected_account, expected_folder):
    titles = [title for _key, title, _labels in memory_utils._render_recall(_policy(), _sections(), '', language=lang)]
    assert expected_account in titles
    assert expected_folder in titles
    # Bracket tag and sources attribute stay canonical for downstream source tracking.
    rendered = memory_utils.render_memory_context('[测试]\n- a', {'account', 'chat'})
    assert rendered.startswith('<memory_context sources="account,chat">\n')
    assert rendered.endswith('\n</memory_context>')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'lang,in_folder,expected_system,expected_prefix,expected_folder_rule',
    [
        (
            'zh-CN',
            True,
            '你是 Open WebUI 的私有记忆整理助手。只返回有效的 JSON。',
            '回顾刚完成的这轮对话',
            '能打开此分组的人共享',
        ),
        (
            'zh-TW',
            True,
            '你是 Open WebUI 的私有記憶整理助手。只回傳有效的 JSON。',
            '回顧剛完成的這輪對話',
            '能開啟此資料夾的人共享',
        ),
        (
            'en-US',
            True,
            "You are Open WebUI's private memory reviewer. Return only valid JSON.",
            'Review the completed conversation turn',
            'everyone who can open this folder',
        ),
    ],
)
async def test_generate_memory_operations_prompt_language(
    monkeypatch, lang, in_folder, expected_system, expected_prefix, expected_folder_rule
):
    captured = {}

    async def fake_generate_chat_completion(request, form_data, user):
        captured['form_data'] = form_data
        return {
            'choices': [
                {'message': {'content': '{"operations": [{"action": "add", "type": "user", "content": "偏好简洁回答"}]}'}}
            ]
        }

    monkeypatch.setattr('open_webui.utils.chat.generate_chat_completion', fake_generate_chat_completion)

    ops = await memory_utils._generate_memory_operations(
        request=None,
        user=_user_dict(),
        model_id='m1',
        metadata={'language': lang, 'chat_id': 'c1', 'message_id': 'msg1'},
        in_folder=in_folder,
        existing_text='- id=m1 scope=account type=user path= content=旧偏好',
        transcript='user: 我喜欢简洁回答',
    )

    messages = captured['form_data']['messages']
    assert messages[0]['role'] == 'system'
    assert messages[0]['content'] == expected_system
    assert messages[1]['content'].startswith(expected_prefix)
    assert expected_folder_rule in messages[1]['content']
    # JSON schema and enum values stay English so response parsing and DB validation stay compatible.
    assert '"action":"add","type":"user|context"' in messages[1]['content']
    assert '"scope"' not in messages[1]['content'] or 'scope=account' in messages[1]['content']
    assert '- id=m1 scope=account type=user path= content=旧偏好' in messages[1]['content']
    assert 'user: 我喜欢简洁回答' in messages[1]['content']
    assert ops == [{'action': 'add', 'type': 'user', 'content': '偏好简洁回答'}]


@pytest.mark.asyncio
async def test_generate_memory_operations_falls_back_to_user_settings_language(monkeypatch):
    captured = {}

    async def fake_generate_chat_completion(request, form_data, user):
        captured['form_data'] = form_data
        return {'choices': [{'message': {'content': '{"operations": []}'}}]}

    monkeypatch.setattr('open_webui.utils.chat.generate_chat_completion', fake_generate_chat_completion)

    # metadata carries no language (e.g. background run) -> persisted user ui.language used.
    ops = await memory_utils._generate_memory_operations(
        request=None,
        user=_user_dict('zh-CN'),
        model_id='m1',
        metadata={'chat_id': 'c1'},
        in_folder=False,
        existing_text='(none)',
        transcript='user: hi',
    )
    messages = captured['form_data']['messages']
    assert messages[0]['content'] == '你是 Open WebUI 的私有记忆整理助手。只返回有效的 JSON。'
    assert '能打开此分组的人共享' not in messages[1]['content']
    assert ops == []
