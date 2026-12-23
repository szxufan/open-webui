"""Hidden turn-time comment handling in user message content."""

from open_webui.utils.misc import (
    get_content_from_message,
    set_last_user_message_content,
)
from open_webui.utils.skills import apply_skills_create_prompt

PREFIX = '<!-- current_time: 2026-12-23 14:30 UTC+08:00 -->\n\n'
FILE_CONTEXT = '<attached_files>\n<file>notes</file>\n</attached_files>\n\n'


def test_get_content_strips_time_prefix_from_string_and_list():
    assert get_content_from_message({'content': PREFIX + '你好'}) == '你好'
    assert get_content_from_message({'content': FILE_CONTEXT + PREFIX + '带文件'}) == '带文件'

    user_comment = '<!-- 用户自己的注释 -->\n正文'
    assert get_content_from_message({'content': PREFIX + user_comment}) == user_comment

    parts = [
        {'type': 'text', 'text': PREFIX + '看图'},
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,abc'}},
    ]
    assert get_content_from_message({'content': parts}) == '看图'


def test_set_last_user_message_content_preserves_time_and_file_prefixes():
    msg = {'role': 'user', 'content': PREFIX + '原文'}
    set_last_user_message_content('新文本', [msg])
    assert msg['content'] == PREFIX + '新文本'
    assert get_content_from_message(msg) == '新文本'

    # Both prefixes together, in either order.
    for original in (FILE_CONTEXT + PREFIX + '原文', PREFIX + FILE_CONTEXT + '原文'):
        msg = {'role': 'user', 'content': original}
        set_last_user_message_content('替换后', [msg])
        assert msg['content'].endswith('替换后')
        assert FILE_CONTEXT in msg['content'] and PREFIX in msg['content']
        assert get_content_from_message(msg) == '替换后'

    # List content keeps its time prefix on the text part and leaves file context part alone.
    parts = [
        {'type': 'text', 'text': FILE_CONTEXT},
        {'type': 'text', 'text': PREFIX + '原文'},
        {'type': 'image_url', 'image_url': {'url': 'https://example.com/a.png'}},
    ]
    msg = {'role': 'user', 'content': parts}
    set_last_user_message_content('替换后', [msg])
    assert parts[0]['text'] == FILE_CONTEXT
    assert parts[1]['text'] == PREFIX + '替换后'
    assert get_content_from_message(msg) == '替换后'


def test_skill_create_command_still_matches_with_time_prefix():
    messages = [{'role': 'user', 'content': PREFIX + '/skills:create 周报助手'}]
    assert apply_skills_create_prompt(messages, allowed=True, denial_reason='disabled') is True
    assert messages[0]['content'].startswith(PREFIX)
    assert get_content_from_message(messages[0])
