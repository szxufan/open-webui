"""AI-only tools for the user-scoped Subagent V2 runtime."""

from fastapi import Request

from open_webui.utils.json_codec import JSONCodec


async def list_subagent_sessions(
    subagent_id: str,
    __request__: Request = None,
    __user__: dict = None,
    __chat_id__: str = None,
    __metadata__: dict = None,
) -> str:
    """List saved AI sessions between the current Folder and one subagent, so a session can be continued later.

    :param subagent_id: The target subagent ID. Include even sessions whose communication permission was later revoked.
    :return: JSON containing matching sessions, their titles, summaries, state and whether they can be continued.
    """
    if __request__ is None or not (__user__ or {}).get('id') or not __chat_id__:
        return JSONCodec.dumps({'error': 'Subagent V2 requires user and chat context.'})
    subagent_id = (subagent_id or '').strip()
    if not subagent_id:
        return JSONCodec.dumps({'error': 'subagent_id is required.'})

    from open_webui.utils.subagent_v2 import list_sessions_for_ai

    result = await list_sessions_for_ai(
        __request__,
        __user__,
        __chat_id__,
        subagent_id,
    )
    return JSONCodec.dumps(result, ensure_ascii=False)


async def communicate_with_subagent(
    subagent_id: str,
    task: str,
    context: str = '',
    session_id: str = '',
    title: str = '',
    background: bool = False,
    file_ids: list[str] | None = None,
    image_urls: list[str] | None = None,
    __request__: Request = None,
    __user__: dict = None,
    __chat_id__: str = None,
    __message_id__: str = None,
    __metadata__: dict = None,
) -> str:
    """Create or continue a persistent AI session with one of the user's configured subagents.

    Omit session_id to start a new saved session in the target subagent's Folder. Pass session_id from
    list_subagent_sessions to continue that exact conversation with its complete history. The target subagent
    receives your Folder/AI identity as part of its system context, not as a human user message.

    :param subagent_id: The target subagent ID allowed to communicate with the current Folder.
    :param task: The specific task or follow-up message for the subagent.
    :param context: Relevant context for a new session; ignored when continuing an existing session.
    :param session_id: Optional existing session ID. Omit to create a new saved session.
    :param title: Short session title for a new session.
    :param background: Return immediately and deliver the report back to this chat when complete. Default false.
    :param file_ids: Optional IDs of files or images attached to this chat (or owned by you) to give the subagent.
    :param image_urls: Optional image URLs, such as URLs from previously generated images, to give the subagent.
    :return: The subagent's reply and session/chat IDs, or a dispatch handle when background is true.
    """
    if __request__ is None or not (__user__ or {}).get('id') or not __chat_id__:
        return 'Error: Subagent V2 requires user and chat context.'
    subagent_id = (subagent_id or '').strip()
    if not subagent_id:
        return 'Error: subagent_id is required.'

    from open_webui.utils.subagent_v2 import communicate

    return await communicate(
        __request__,
        __user__,
        __chat_id__,
        subagent_id,
        task,
        context=context,
        session_id=(session_id or '').strip() or None,
        title=title,
        background=background,
        source_message_id=__message_id__,
        metadata=__metadata__ or {},
        file_ids=file_ids,
        image_urls=image_urls,
    )
