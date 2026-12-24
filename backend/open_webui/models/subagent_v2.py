"""User-scoped Subagent V2 definitions and execution session records."""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import uuid4

from open_webui.internal.db import Base, get_async_db_context
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import JSON, BigInteger, Boolean, Column, Index, Text, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


# Database schema


class SubagentV2(Base):
    __tablename__ = 'subagent_v2'

    id = Column(Text, primary_key=True)
    user_id = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True, default='')
    model_id = Column(Text, nullable=False)
    folder_id = Column(Text, nullable=False)
    allowed_folder_ids = Column(JSON, nullable=False, default=list)
    web_search_enabled = Column(Boolean, nullable=False, default=False, server_default='0')
    image_generation_enabled = Column(Boolean, nullable=False, default=False, server_default='0')
    video_generation_enabled = Column(Boolean, nullable=False, default=False, server_default='0')
    code_interpreter_enabled = Column(Boolean, nullable=False, default=False, server_default='0')
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index('ix_subagent_v2_user_id', 'user_id'),
        Index('ix_subagent_v2_user_folder', 'user_id', 'folder_id'),
    )


class SubagentV2Session(Base):
    __tablename__ = 'subagent_v2_session'

    id = Column(Text, primary_key=True)
    user_id = Column(Text, nullable=False)
    agent_id = Column(Text, nullable=False)  # Target subagent ID; no FK so deleting the definition keeps history.
    agent_name = Column(Text, nullable=True, default='')
    chat_id = Column(Text, nullable=False)
    source_folder_id = Column(Text, nullable=True)
    source_folder_name = Column(Text, nullable=True)
    source_folder_icon = Column(Text, nullable=True)
    source_chat_id = Column(Text, nullable=True)
    source_model_id = Column(Text, nullable=True)
    target_folder_id = Column(Text, nullable=True)
    call_chain = Column(JSON, nullable=False, default=list)
    status = Column(Text, nullable=False, default='active')
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index('ix_subagent_v2_session_chat_id', 'chat_id', unique=True),
        Index('ix_subagent_v2_session_user_source_agent', 'user_id', 'source_folder_id', 'agent_id'),
        Index('ix_subagent_v2_session_user_agent', 'user_id', 'agent_id'),
        Index('ix_subagent_v2_session_user_target', 'user_id', 'target_folder_id'),
    )


# Pydantic models and forms


def _non_blank(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('must be a non-empty string')
    return value.strip()


def _dedupe_folder_ids(value: list[str] | None) -> list[str] | None:
    if value is None:
        raise ValueError('allowed_folder_ids cannot be null')
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError('allowed_folder_ids elements must be non-empty strings')
        if item not in result:
            result.append(item)
    return result


class SubagentV2Form(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=2000)
    model_id: str = Field(min_length=1)
    folder_id: str = Field(min_length=1)
    allowed_folder_ids: list[str] = Field(default_factory=list)
    web_search_enabled: bool = False
    image_generation_enabled: bool = False
    video_generation_enabled: bool = False
    code_interpreter_enabled: bool = False

    @field_validator('name', 'model_id', 'folder_id')
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        return _non_blank(value)

    @field_validator('allowed_folder_ids')
    @classmethod
    def validate_allowed_folder_ids(cls, value: list[str]) -> list[str]:
        return _dedupe_folder_ids(value)


class SubagentV2UpdateForm(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    model_id: str | None = Field(default=None, min_length=1)
    folder_id: str | None = Field(default=None, min_length=1)
    allowed_folder_ids: list[str] | None = None
    web_search_enabled: bool | None = None
    image_generation_enabled: bool | None = None
    video_generation_enabled: bool | None = None
    code_interpreter_enabled: bool | None = None

    @field_validator('name', 'model_id', 'folder_id')
    @classmethod
    def validate_optional_required_text(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError('field cannot be null')
        return _non_blank(value)

    @field_validator('description')
    @classmethod
    def validate_optional_description(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError('description cannot be null')
        return value

    @field_validator('allowed_folder_ids')
    @classmethod
    def validate_optional_allowed_folder_ids(cls, value: list[str] | None) -> list[str] | None:
        return _dedupe_folder_ids(value)


class SubagentV2Model(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra='allow')

    id: str
    user_id: str
    name: str
    description: str | None = ''
    model_id: str
    folder_id: str
    allowed_folder_ids: list[str] = Field(default_factory=list)
    web_search_enabled: bool = False
    image_generation_enabled: bool = False
    video_generation_enabled: bool = False
    code_interpreter_enabled: bool = False
    created_at: int
    updated_at: int


class SubagentV2Response(SubagentV2Model):
    folder_name: str | None = None
    system_prompt: str | None = None
    folder_icon: str | None = None


class SubagentV2SessionModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra='allow')

    id: str
    user_id: str
    agent_id: str
    agent_name: str | None = ''
    chat_id: str
    source_folder_id: str | None = None
    source_folder_name: str | None = None
    source_folder_icon: str | None = None
    source_chat_id: str | None = None
    source_model_id: str | None = None
    target_folder_id: str | None = None
    call_chain: list = Field(default_factory=list)
    status: str = 'active'
    created_at: int
    updated_at: int


SubagentV2CreateForm = SubagentV2Form
SubagentV2SessionResponse = SubagentV2SessionModel


def _now() -> int:
    return int(time.time())


# Table APIs


class SubagentV2s:
    async def get(self, id: str, user_id: str, db: AsyncSession | None = None) -> SubagentV2Model | None:
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2).filter_by(id=id, user_id=user_id))
            row = result.scalars().first()
            return SubagentV2Model.model_validate(row) if row else None

    async def get_by_id_and_user_id(
        self, id: str, user_id: str, db: AsyncSession | None = None
    ) -> SubagentV2Model | None:
        return await self.get(id, user_id, db=db)

    async def list(self, user_id: str, db: AsyncSession | None = None) -> list[SubagentV2Model]:
        async with get_async_db_context(db) as session:
            result = await session.execute(
                select(SubagentV2)
                .filter_by(user_id=user_id)
                .order_by(SubagentV2.updated_at.desc(), SubagentV2.created_at.desc())
            )
            return [SubagentV2Model.model_validate(row) for row in result.scalars().all()]

    async def create(
        self,
        user_id: str,
        form: SubagentV2Form | dict,
        db: AsyncSession | None = None,
    ) -> SubagentV2Model:
        if isinstance(form, dict):
            form = SubagentV2Form.model_validate(form)
        now = _now()
        row = SubagentV2(
            id=str(uuid4()),
            user_id=user_id,
            name=form.name,
            description=form.description,
            model_id=form.model_id,
            folder_id=form.folder_id,
            allowed_folder_ids=list(form.allowed_folder_ids or []),
            web_search_enabled=form.web_search_enabled,
            image_generation_enabled=form.image_generation_enabled,
            video_generation_enabled=form.video_generation_enabled,
            code_interpreter_enabled=form.code_interpreter_enabled,
            created_at=now,
            updated_at=now,
        )
        async with get_async_db_context(db) as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return SubagentV2Model.model_validate(row)

    async def update(
        self,
        id: str,
        user_id: str,
        form: SubagentV2UpdateForm | dict,
        db: AsyncSession | None = None,
    ) -> SubagentV2Model | None:
        if isinstance(form, dict):
            form = SubagentV2UpdateForm.model_validate(form)
        values = form.model_dump(exclude_unset=True)
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2).filter_by(id=id, user_id=user_id))
            row = result.scalars().first()
            if not row:
                return None
            for key, value in values.items():
                if key == 'allowed_folder_ids':
                    value = list(value or [])
                setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            await session.refresh(row)
            return SubagentV2Model.model_validate(row)

    async def delete(self, id: str, user_id: str, db: AsyncSession | None = None) -> bool:
        """Delete a definition only. Execution sessions and their snapshots are kept."""
        async with get_async_db_context(db) as session:
            result = await session.execute(delete(SubagentV2).where(SubagentV2.id == id, SubagentV2.user_id == user_id))
            await session.commit()
            return bool(result.rowcount and result.rowcount > 0)

    async def group_allows(
        self,
        user_id: str,
        from_folder_id: str,
        to_folder_id: str,
        db: AsyncSession | None = None,
    ) -> bool:
        """Whether from_folder_id has a definition explicitly listing to_folder_id in allowed_folder_ids.

        Same-folder pairs are not exempt: from_folder_id == to_folder_id requires that ID in the list too.
        """
        if not user_id or not from_folder_id or not to_folder_id:
            return False
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2).filter_by(user_id=user_id, folder_id=from_folder_id))
            rows = result.scalars().all()
        return any(to_folder_id in (row.allowed_folder_ids or []) for row in rows)

    async def is_mutual(
        self,
        user_id: str,
        source_folder_id: str,
        target_folder_id: str,
        db: AsyncSession | None = None,
    ) -> bool:
        if not source_folder_id or not target_folder_id:
            return False
        if not await self.group_allows(user_id, source_folder_id, target_folder_id, db=db):
            return False
        return await self.group_allows(user_id, target_folder_id, source_folder_id, db=db)

    async def has_folder_assignments(
        self,
        user_id: str,
        folder_ids: list[str],
        db: AsyncSession | None = None,
    ) -> bool:
        if not user_id or not folder_ids:
            return False
        async with get_async_db_context(db) as session:
            result = await session.execute(
                select(SubagentV2.id)
                .where(SubagentV2.user_id == user_id, SubagentV2.folder_id.in_(folder_ids))
                .limit(1)
            )
            return result.first() is not None

    async def clear_deleted_folder_references(
        self,
        user_id: str,
        folder_ids: list[str],
        db: AsyncSession | None = None,
    ) -> None:
        targets = set(folder_ids or [])
        if not user_id or not targets:
            return
        now = _now()
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2).where(SubagentV2.user_id == user_id))
            for agent in result.scalars().all():
                allowed = agent.allowed_folder_ids or []
                if any(folder_id in targets for folder_id in allowed):
                    agent.allowed_folder_ids = [folder_id for folder_id in allowed if folder_id not in targets]
                    agent.updated_at = now

            sessions_result = await session.execute(
                select(SubagentV2Session).where(
                    SubagentV2Session.user_id == user_id,
                    or_(
                        SubagentV2Session.target_folder_id.in_(targets),
                        SubagentV2Session.source_folder_id.in_(targets),
                    ),
                )
            )
            for row in sessions_result.scalars().all():
                if row.target_folder_id in targets:
                    row.target_folder_id = None
                if row.source_folder_id in targets:
                    row.source_folder_id = None
                row.updated_at = now
            await session.commit()

    async def list_source_shared_chat_ids(
        self,
        user_id: str,
        source_folder_id: str,
        db: AsyncSession | None = None,
    ) -> list[str]:
        return await subagent_v2_sessions.list_source_shared_chat_ids(user_id, source_folder_id, db=db)


class SubagentV2Sessions:
    async def get_session(self, id: str, user_id: str, db: AsyncSession | None = None) -> SubagentV2SessionModel | None:
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2Session).filter_by(id=id, user_id=user_id))
            row = result.scalars().first()
            return SubagentV2SessionModel.model_validate(row) if row else None

    async def get_by_chat_id(
        self, chat_id: str, user_id: str | None = None, db: AsyncSession | None = None
    ) -> SubagentV2SessionModel | None:
        filters = {'chat_id': chat_id}
        if user_id is not None:
            filters['user_id'] = user_id
        async with get_async_db_context(db) as session:
            result = await session.execute(select(SubagentV2Session).filter_by(**filters))
            row = result.scalars().first()
            return SubagentV2SessionModel.model_validate(row) if row else None

    async def create_session(
        self,
        data: Any | None = None,
        db: AsyncSession | None = None,
        **kwargs,
    ) -> SubagentV2SessionModel:
        if isinstance(data, BaseModel):
            payload = data.model_dump()
        elif isinstance(data, dict):
            payload = dict(data)
        elif data is not None:
            payload = {
                column.name: getattr(data, column.name)
                for column in SubagentV2Session.__table__.columns
                if hasattr(data, column.name)
            }
        else:
            payload = {}
        payload.update(kwargs)

        column_names = {column.name for column in SubagentV2Session.__table__.columns}
        values = {key: value for key, value in payload.items() if key in column_names}

        now = _now()
        values.setdefault('id', str(uuid4()))
        if not values.get('id'):
            values['id'] = str(uuid4())
        values['call_chain'] = list(values.get('call_chain') or [])
        if not values.get('status'):
            values['status'] = 'active'
        values.setdefault('created_at', now)
        values.setdefault('updated_at', now)

        row = SubagentV2Session(**values)
        async with get_async_db_context(db) as session:
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise
            await session.refresh(row)
            return SubagentV2SessionModel.model_validate(row)

    async def update_session(
        self,
        id: str,
        fields: dict,
        db: AsyncSession | None = None,
        *,
        user_id: str,
        **kwargs,
    ) -> SubagentV2SessionModel | None:
        updates = dict(fields or {})
        updates.update(kwargs)
        column_names = {
            column.name for column in SubagentV2Session.__table__.columns if column.name not in ('id', 'user_id')
        }
        updates = {key: value for key, value in updates.items() if key in column_names}
        updates['updated_at'] = _now()

        async with get_async_db_context(db) as session:
            result = await session.execute(
                select(SubagentV2Session).where(SubagentV2Session.id == id, SubagentV2Session.user_id == user_id)
            )
            row = result.scalars().first()
            if not row:
                return None
            for key, value in updates.items():
                if key == 'call_chain':
                    value = list(value or [])
                setattr(row, key, value)
            await session.commit()
            await session.refresh(row)
            return SubagentV2SessionModel.model_validate(row)

    async def delete_by_chat_id(self, chat_id: str, user_id: str | None = None, db: AsyncSession | None = None) -> bool:
        stmt = delete(SubagentV2Session).where(SubagentV2Session.chat_id == chat_id)
        if user_id is not None:
            stmt = stmt.where(SubagentV2Session.user_id == user_id)
        async with get_async_db_context(db) as session:
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount and result.rowcount > 0)

    async def list_for_source(
        self,
        user_id: str,
        source_folder_id: str,
        target_agent_id: str | None = None,
        db: AsyncSession | None = None,
    ) -> list[SubagentV2SessionModel]:
        stmt = select(SubagentV2Session).filter_by(user_id=user_id, source_folder_id=source_folder_id)
        if target_agent_id is not None:
            stmt = stmt.filter(SubagentV2Session.agent_id == target_agent_id)
        stmt = stmt.order_by(SubagentV2Session.updated_at.desc(), SubagentV2Session.created_at.desc())
        async with get_async_db_context(db) as session:
            result = await session.execute(stmt)
            return [SubagentV2SessionModel.model_validate(row) for row in result.scalars().all()]

    async def list_for_user(
        self,
        user_id: str,
        agent_id: str | None = None,
        db: AsyncSession | None = None,
    ) -> list[SubagentV2SessionModel]:
        stmt = select(SubagentV2Session).filter_by(user_id=user_id)
        if agent_id is not None:
            stmt = stmt.filter(SubagentV2Session.agent_id == agent_id)
        stmt = stmt.order_by(SubagentV2Session.updated_at.desc(), SubagentV2Session.created_at.desc())
        async with get_async_db_context(db) as session:
            result = await session.execute(stmt)
            return [SubagentV2SessionModel.model_validate(row) for row in result.scalars().all()]

    async def list_for_agent(
        self, user_id: str, agent_id: str, db: AsyncSession | None = None
    ) -> list[SubagentV2SessionModel]:
        async with get_async_db_context(db) as session:
            result = await session.execute(
                select(SubagentV2Session)
                .filter_by(user_id=user_id, agent_id=agent_id)
                .order_by(SubagentV2Session.created_at.desc(), SubagentV2Session.updated_at.desc())
            )
            return [SubagentV2SessionModel.model_validate(row) for row in result.scalars().all()]

    async def list_source_shared_chat_ids(
        self,
        user_id: str,
        source_folder_id: str,
        db: AsyncSession | None = None,
    ) -> list[str]:
        """Chat IDs of sessions from source_folder_id whose folders are currently mutually allowed."""
        from open_webui.utils.subagent_v2 import get_source_shared_chat_ids

        return await get_source_shared_chat_ids(user_id, [source_folder_id], db=db)

    async def group_allows(
        self,
        user_id: str,
        from_folder_id: str,
        to_folder_id: str,
        db: AsyncSession | None = None,
    ) -> bool:
        return await subagent_v2s.group_allows(user_id, from_folder_id, to_folder_id, db=db)

    async def is_mutual(
        self,
        user_id: str,
        source_folder_id: str,
        target_folder_id: str,
        db: AsyncSession | None = None,
    ) -> bool:
        return await subagent_v2s.is_mutual(user_id, source_folder_id, target_folder_id, db=db)


subagent_v2s = SubagentV2s()
subagent_v2_sessions = SubagentV2Sessions()


async def group_allows(user_id: str, from_folder_id: str, to_folder_id: str, db: AsyncSession | None = None) -> bool:
    return await subagent_v2s.group_allows(user_id, from_folder_id, to_folder_id, db=db)


async def is_mutual(user_id: str, source_folder_id: str, target_folder_id: str, db: AsyncSession | None = None) -> bool:
    return await subagent_v2s.is_mutual(user_id, source_folder_id, target_folder_id, db=db)


async def list_source_shared_chat_ids(user_id: str, source_folder_id: str, db: AsyncSession | None = None) -> list[str]:
    return await subagent_v2_sessions.list_source_shared_chat_ids(user_id, source_folder_id, db=db)
