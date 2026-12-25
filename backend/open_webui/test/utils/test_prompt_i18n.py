"""Tests for Chinese localization of non-tool default prompts and prompt snippets."""

import re

import pytest

from open_webui.config import (
    CODE_INTERPRETER_PYODIDE_PROMPT,
    DEFAULT_AUTOCOMPLETE_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_CODE_INTERPRETER_PROMPT,
    DEFAULT_EMOJI_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_FOLLOW_UP_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_MOA_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_QUERY_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_REALTIME_CALL_PROMPT_TEMPLATE,
    DEFAULT_REALTIME_TTS_PROMPT_TEMPLATE,
    DEFAULT_RETRIEVAL_PROMPT_TEMPLATE,
    DEFAULT_TAGS_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE,
    DEFAULT_TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE,
    DEFAULT_VOICE_MODE_PROMPT_TEMPLATE,
)
from open_webui.utils.context_compaction import DEFAULT_CONTEXT_COMPACTION_PROMPT
from open_webui.utils.prompt_i18n import (
    conversation_summary_header,
    get_default_template,
    translate_snippet,
)
from open_webui.utils.skill_files import format_skill_content

DEFAULT_TEMPLATE_CASES = [
    ('rag', DEFAULT_RETRIEVAL_PROMPT_TEMPLATE),
    ('context_compaction', DEFAULT_CONTEXT_COMPACTION_PROMPT),
    ('code_interpreter', DEFAULT_CODE_INTERPRETER_PROMPT),
    ('code_interpreter_pyodide', CODE_INTERPRETER_PYODIDE_PROMPT),
    ('tools_function_calling', DEFAULT_TOOLS_FUNCTION_CALLING_PROMPT_TEMPLATE),
    ('title', DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE),
    ('tags', DEFAULT_TAGS_GENERATION_PROMPT_TEMPLATE),
    ('image', DEFAULT_IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE),
    ('follow_up', DEFAULT_FOLLOW_UP_GENERATION_PROMPT_TEMPLATE),
    ('query', DEFAULT_QUERY_GENERATION_PROMPT_TEMPLATE),
    ('autocomplete', DEFAULT_AUTOCOMPLETE_GENERATION_PROMPT_TEMPLATE),
    ('voice_mode', DEFAULT_VOICE_MODE_PROMPT_TEMPLATE),
]

PLACEHOLDER_RE = re.compile(r'\{\{[A-Za-z0-9_:]+\}\}')
XML_TAG_RE = re.compile(r'</?[a-z_]+(?:\s[^<>]*)?>')


@pytest.mark.parametrize('key,default_en', DEFAULT_TEMPLATE_CASES)
@pytest.mark.parametrize('lang', ['zh-CN', 'zh-TW'])
def test_default_templates_localized_keep_placeholders_and_tags(key, default_en, lang):
    localized = get_default_template(key, default_en, None, language=lang)
    assert localized != default_en
    assert any('一' <= ch <= '鿿' for ch in localized)

    # Every {{...}} placeholder and structural XML tag in the default must be preserved.
    assert set(PLACEHOLDER_RE.findall(localized)) == set(PLACEHOLDER_RE.findall(default_en))
    assert set(XML_TAG_RE.findall(localized)) == set(XML_TAG_RE.findall(default_en))


def test_default_template_custom_and_english_behavior():
    custom = 'Custom admin prompt {{PROMPT}}'
    assert get_default_template('title', DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE, custom, language='zh-CN') == custom

    assert get_default_template('title', DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE, None, language='en-US') == (
        DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE
    )
    assert (
        get_default_template('title', DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE, '', language=None)
        == DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE
    )

    # Realtime call prompt keeps function name verbatim for model tool calling.
    rt = get_default_template('realtime_call', 'placeholder', None, language='zh-CN')
    assert 'generate_chat_completion' in rt


def test_realtime_and_moa_placeholders():
    rt_zh = get_default_template('realtime_call', DEFAULT_REALTIME_CALL_PROMPT_TEMPLATE, language='zh-CN')
    assert 'generate_chat_completion' in rt_zh
    tts_zh = get_default_template('realtime_tts', DEFAULT_REALTIME_TTS_PROMPT_TEMPLATE, language='zh-CN')
    assert tts_zh != DEFAULT_REALTIME_TTS_PROMPT_TEMPLATE

    moa = get_default_template('moa', DEFAULT_MOA_GENERATION_PROMPT_TEMPLATE, language='zh-CN')
    assert '{{prompt}}' in moa and '{{responses}}' in moa
    emoji = get_default_template('emoji', DEFAULT_EMOJI_GENERATION_PROMPT_TEMPLATE, language='zh-CN')
    assert '{{prompt}}' in emoji


@pytest.mark.asyncio
async def test_rag_template_localized_and_custom_preserved():
    from open_webui.utils.task import rag_template

    rendered = await rag_template(DEFAULT_RETRIEVAL_PROMPT_TEMPLATE, '资料正文', '问题', language='zh-CN')
    assert rendered.startswith('使用 <context> 中的资料')
    assert '资料正文' in rendered and '<context>' in rendered

    custom = await rag_template('Custom RAG {{CONTEXT}}', '正文', 'q', language='zh-CN')
    assert custom == 'Custom RAG 正文'

    english = await rag_template(DEFAULT_RETRIEVAL_PROMPT_TEMPLATE, 'doc body', 'q', language='en-US')
    assert english.startswith("Answer the user's message using the sources")


def test_conversation_summary_header_and_snippets():
    assert conversation_summary_header(language='zh-CN') == '[对话摘要]\n'
    assert conversation_summary_header(language='zh-TW') == '[對話摘要]\n'
    assert conversation_summary_header(language='en-US') == '[CONVERSATION SUMMARY]\n'
    assert translate_snippet('Additional supporting files omitted.', language='zh-CN') == '其余辅助文件已省略。'
    assert translate_snippet('Custom notice', language='zh-CN') == 'Custom notice'


def test_skill_format_content_localized():
    page = {'content': 'body', 'next_offset': 100}
    zh = format_skill_content(page, 'skill-1', True, language='zh-CN')
    assert '技能说明已截断。' in zh and 'next_offset: 100' in zh
    assert format_skill_content(page, 'skill-1', True) == (
        'body\nSkill instructions truncated.\nSkill ID: "skill-1".\nnext_offset: 100'
    )


def test_subagent_v2_identity_and_format_result():
    from open_webui.utils.subagent_v2 import (
        SOURCE_IDENTITY_MARKER,
        _format_result,
        _identity_prompt,
        ensure_identity_system_prompt,
    )

    identity = {
        'folder_name': '研究组',
        'folder_id': 'folder-1',
        'source_chat_id': 'chat-src',
        'model_id': 'gpt-test',
    }
    zh_id = _identity_prompt(identity, language='zh-CN')
    assert zh_id.startswith(f'{SOURCE_IDENTITY_MARKER}\n')
    assert '另一个 AI 智能体' in zh_id and '研究组' in zh_id and 'chat-src' in zh_id

    # Identity prompt dedup via marker still works across languages.
    msgs = [{'role': 'user', 'content': 'hi'}]
    once = ensure_identity_system_prompt(msgs, {'source_identity': identity}, language='zh-CN')
    twice = ensure_identity_system_prompt(once, {'source_identity': identity}, language='zh-CN')
    assert once == twice
    assert SOURCE_IDENTITY_MARKER in once[0]['content']

    en_id = _identity_prompt(identity, language='en-US')
    assert 'You are talking to another AI agent, not to a human user.' in en_id

    completed = {'status': 'completed', 'summary': '做完了', 'session_id': 's1', 'chat_id': 'c1'}
    assert _format_result(completed, language='zh-CN') == '会话 ID: s1\n子代理对话: c1\n\n做完了'
    assert _format_result(completed) == 'Session ID: s1\nSubagent chat: c1\n\n做完了'

    waiting = {**completed, 'status': 'waiting'}
    zh_waiting = _format_result(waiting, language='zh-CN')
    assert zh_waiting.startswith('子代理会话正在等待人工工具审批')
    assert 'Session ID' not in zh_waiting and 's1' in zh_waiting

    with_images = {**completed, 'images': ['https://example.com/a.png']}
    zh_img = _format_result(with_images, language='zh-CN')
    assert '请把下面的 Markdown 图片链接' in zh_img
    assert '![Subagent image 1](https://example.com/a.png)' in zh_img


def test_v1_report_structural_fields_stay_parseable():
    # Frontend SubagentResultRow.svelte regexes must still match Chinese-mode V1 reports.
    report = '\n'.join(
        [
            '[ASYNC SUBAGENT COMPLETE - del-1]',
            '你之前派出的一个后台子代理已完成。如果还有其他子代理在运行，请用一行简短回复。',
            '',
            'Title: 调研任务',
            'Original task: 做调研',
            'Context provided: 背景',
            'Subagent chat: chat-123',
            'Status: completed   Duration: 2.0s',
            '--- RESULT ---',
            '最终总结正文',
        ]
    )
    assert re.search(r'^\[ASYNC SUBAGENT COMPLETE - .*\]$', report, re.M)
    assert re.search(r'^Title: (.*)\nOriginal task: ', report, re.M).group(1) == '调研任务'
    assert re.search(r'^Subagent chat: (.*)$', report, re.M).group(1) == 'chat-123'
    assert re.search(r'^Status: (\S+)', report, re.M).group(1) == 'completed'
    assert '--- RESULT ---' in report
