"""Localized default prompts and prompt snippets for Chinese UI locales.

Custom admin/user-configured templates are never overridden: a template is replaced only
when it is empty or equals its built-in English default. Structural markers, JSON keys,
tool names and enum values stay unchanged.
"""

from __future__ import annotations

from typing import Any

from open_webui.tools.builtin_i18n import normalize_tool_language, resolve_tool_language

_SNIPPETS_ZH_CN = {
    'Additional supporting files omitted.': '其余辅助文件已省略。',
    'Skill instructions truncated.': '技能说明已截断。',
    'More locations omitted; narrow the pattern or specify path.': '更多位置已省略；请缩小匹配模式或指定 path。',
}

_SNIPPETS_ZH_TW = {
    'Additional supporting files omitted.': '其餘輔助檔案已省略。',
    'Skill instructions truncated.': '技能說明已截斷。',
    'More locations omitted; narrow the pattern or specify path.': '更多位置已省略；請縮小匹配模式或指定 path。',
}


def prompt_locale(
    language: str | None = None,
    *,
    user: Any = None,
    metadata: dict | None = None,
    extra_params: dict | None = None,
) -> str | None:
    """Resolve normalized Chinese locale ('zh-CN' / 'zh-TW') or None."""
    if language is None and user is not None:
        extra_params = extra_params or {}
        extra_params = {**extra_params, '__user__': user}
    resolved = language or resolve_tool_language(extra_params=extra_params, metadata=metadata)
    return normalize_tool_language(resolved)


def pick_text(
    zh_cn: str,
    zh_tw: str,
    default: str,
    *,
    language: str | None = None,
    user: Any = None,
    metadata: dict | None = None,
) -> str:
    """Pick localized literal for Chinese locales, falling back to ``default``."""
    locale = prompt_locale(language, user=user, metadata=metadata)
    if locale == 'zh-CN':
        return zh_cn
    if locale == 'zh-TW':
        return zh_tw
    return default


def get_default_template(
    key: str,
    default_en: str,
    template: str | None = None,
    *,
    language: str | None = None,
    user: Any = None,
    metadata: dict | None = None,
) -> str:
    """Return localized default template only when ``template`` is empty or equals ``default_en``."""
    if template is not None and template.strip() and template != default_en:
        return template

    locale = prompt_locale(language, user=user, metadata=metadata)
    if locale is None:
        return default_en

    from open_webui.utils.prompt_i18n import zh_cn, zh_tw

    templates = zh_cn.TEMPLATES if locale == 'zh-CN' else zh_tw.TEMPLATES
    return templates.get(key, default_en)


def conversation_summary_header(language: str | None = None, *, metadata: dict | None = None) -> str:
    """Prefix line (with trailing newline) used when injecting a conversation summary into messages."""
    locale = prompt_locale(language, metadata=metadata)
    if locale == 'zh-CN':
        return '[对话摘要]\n'
    if locale == 'zh-TW':
        return '[對話摘要]\n'
    return '[CONVERSATION SUMMARY]\n'


def translate_snippet(text: str | None, language: str | None = None, *, user: Any = None) -> str:
    """Translate known fixed skill/manifest notice strings for Chinese locales."""
    if not isinstance(text, str):
        return text
    locale = prompt_locale(language, user=user)
    if locale == 'zh-CN':
        return _SNIPPETS_ZH_CN.get(text, text)
    if locale == 'zh-TW':
        return _SNIPPETS_ZH_TW.get(text, text)
    return text
