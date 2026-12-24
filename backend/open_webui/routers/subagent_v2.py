"""Management API for user-scoped Subagent V2 definitions. AI execution uses internal tools."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from open_webui.models.chats import Chats
from open_webui.models.config import Config
from open_webui.models.folders import Folders
from open_webui.models.subagent_v2 import (
    SubagentV2Form,
    SubagentV2Model,
    SubagentV2Response,
    SubagentV2SessionModel,
    SubagentV2UpdateForm,
    subagent_v2_sessions,
    subagent_v2s,
)
from open_webui.utils.auth import get_verified_user

log = logging.getLogger(__name__)

router = APIRouter()


async def _check_permission(user) -> None:
    if user.role == 'admin':
        return
    from open_webui.utils.access_control import has_permission

    if not await has_permission(user.id, 'features.subagents', await Config.get('user.permissions')):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Subagent permission denied')


async def _validate_form(user, form: SubagentV2Form) -> None:
    folder_ids = [form.folder_id, *(form.allowed_folder_ids or [])]
    for folder_id in dict.fromkeys(folder_ids):
        folder = await Folders.get_folder_by_id_and_user_id(folder_id, user.id)
        if not folder:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f'Folder is not available to you: {folder_id}',
            )


async def _validate_model(request: Request, user, model_id: str) -> None:
    from open_webui.utils.models import get_filtered_models

    model = (request.app.state.MODELS or {}).get(model_id)
    if not model:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Model is not available')
    if not await get_filtered_models([model], user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Model access denied')


async def _response(user_id: str, model: SubagentV2Model) -> SubagentV2Response:
    folder = await Folders.get_folder_by_id_and_user_id(model.folder_id, user_id)
    data = folder.data if folder and isinstance(folder.data, dict) else {}
    icon = folder.meta.get('icon') if folder and isinstance(folder.meta, dict) else None
    return SubagentV2Response(
        **model.model_dump(),
        folder_name=folder.name if folder else None,
        system_prompt=data.get('system_prompt') if isinstance(data.get('system_prompt'), str) else None,
        folder_icon=icon if isinstance(icon, str) else None,
    )


@router.get('', response_model=list[SubagentV2Response])
async def list_subagents(request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    models = await subagent_v2s.list(user.id)
    return [await _response(user.id, model) for model in models]


@router.post('', response_model=SubagentV2Response, status_code=status.HTTP_201_CREATED)
async def create_subagent(form: SubagentV2Form, request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    await _validate_form(user, form)
    await _validate_model(request, user, form.model_id)
    model = await subagent_v2s.create(user.id, form)
    return await _response(user.id, model)


@router.get('/sessions', response_model=list[SubagentV2SessionModel])
async def list_all_subagent_sessions(request: Request, agent_id: str | None = None, user=Depends(get_verified_user)):
    await _check_permission(user)
    return await _session_rows(user.id, await subagent_v2_sessions.list_for_user(user.id, agent_id=agent_id))


@router.get('/{agent_id}', response_model=SubagentV2Response)
async def get_subagent(agent_id: str, request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    model = await subagent_v2s.get(agent_id, user.id)
    if not model:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Subagent not found')
    return await _response(user.id, model)


@router.put('/{agent_id}', response_model=SubagentV2Response)
async def update_subagent(agent_id: str, form: SubagentV2UpdateForm, request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    current = await subagent_v2s.get(agent_id, user.id)
    if not current:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Subagent not found')
    values = current.model_dump()
    values.update(form.model_dump(exclude_unset=True))
    merged = SubagentV2Form(**values)
    await _validate_form(user, merged)
    await _validate_model(request, user, merged.model_id)
    model = await subagent_v2s.update(agent_id, user.id, form)
    return await _response(user.id, model)


@router.delete('/{agent_id}')
async def delete_subagent(agent_id: str, request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    if not await subagent_v2s.delete(agent_id, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Subagent not found')
    return {'status': True}


async def _session_rows(user_id: str, sessions) -> list[SubagentV2SessionModel]:
    from open_webui.utils.subagent_v2 import session_status_from_message

    result = []
    for session in sessions:
        chat = await Chats.get_chat_by_id(session.chat_id)
        if chat and chat.user_id == user_id and chat.current_message_id:
            message = await Chats.get_message_by_id_and_message_id(chat.id, chat.current_message_id)
            session = session.model_copy(
                update={
                    'status': session_status_from_message(message, session.status),
                    'updated_at': chat.updated_at,
                }
            )
        result.append(session)
    result.sort(key=lambda item: item.updated_at, reverse=True)
    return result


@router.get('/{agent_id}/sessions', response_model=list[SubagentV2SessionModel])
async def list_subagent_sessions(agent_id: str, request: Request, user=Depends(get_verified_user)):
    await _check_permission(user)
    return await _session_rows(user.id, await subagent_v2_sessions.list_for_user(user.id, agent_id=agent_id))
