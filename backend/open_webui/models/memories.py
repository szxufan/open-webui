"""Long-term memory storage for per-user context recall."""

from __future__ import annotations

import asyncio
import time
import uuid
import weakref
from typing import Literal

from open_webui.internal.db import Base, get_async_db_context
from open_webui.models.users import User, UserIdNameResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import JSON, BigInteger, Column, Index, String, Text, and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession


class Memory(Base):  # user memory store
    """Stores user-created memory entries linked to a vector collection."""

    __tablename__ = 'memory'
    __table_args__ = (
        Index('ix_memory_id_user_id', 'id', 'user_id'),
        Index('ix_memory_user_id_folder_id', 'user_id', 'folder_id'),
        Index('ix_memory_user_id_chat_id', 'user_id', 'chat_id'),
    )

    id = Column(String, primary_key=True, unique=True)
    user_id = Column(String, index=True)
    type = Column(String, default='context', server_default='context', index=True)
    path = Column(Text, nullable=True)
    # Scope: account memories leave both null, folder memories set folder_id (and user_id is who added them),
    # chat memories set chat_id.
    folder_id = Column(Text, nullable=True)
    chat_id = Column(Text, nullable=True)
    content = Column(Text)  # free-form text learned from conversation
    meta = Column(JSON, nullable=True)
    updated_at = Column(BigInteger)  # epoch seconds
    created_at = Column(BigInteger)  # epoch seconds


class MemoryModel(BaseModel):
    """Pydantic mirror of the Memory table row."""

    id: str
    user_id: str
    type: Literal['user', 'context'] = 'context'
    path: str | None = None
    folder_id: str | None = None
    chat_id: str | None = None
    content: str
    meta: dict | None = None
    updated_at: int  # timestamp in epoch
    created_at: int  # timestamp in epoch
    model_config = ConfigDict(from_attributes=True)  # allows ORM mapping


class MemoryUserResponse(MemoryModel):
    user: UserIdNameResponse | None = None


async def _memory_in_scope(
    db: AsyncSession,
    memory_id: str,
    user_id: str,
    visible_ids: set[str] | None,
    folder_id: str | None = None,
) -> Memory:
    """A memory the caller may change; with ``visible_ids``, only one the chat's policy can see."""
    memory = await db.get(Memory, memory_id)
    if not memory or (visible_ids is not None and memory_id not in visible_ids):
        raise ValueError(f'Memory not found: {memory_id}')
    if visible_ids is None:
        allowed = (memory.folder_id == folder_id) if memory.folder_id else (memory.user_id == user_id)
    else:
        allowed = memory.user_id == user_id or (folder_id is not None and memory.folder_id == folder_id)
    if not allowed:
        raise ValueError(f'Memory not found: {memory_id}')
    return memory


class MemoriesTable:
    def __init__(self):
        # The duplicate check and insert stay in one critical section until commit.
        # Weak values avoid retaining users after their writes finish.
        self._write_locks = weakref.WeakValueDictionary()

    def _write_lock(self, user_id: str) -> asyncio.Lock:
        lock = self._write_locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._write_locks[user_id] = lock
        return lock

    @staticmethod
    def normalize_memory_type(memory_type: str | None = None) -> str:
        return 'user' if memory_type == 'user' else 'context'

    async def insert_new_memory(
        self,
        user_id: str,
        content: str,
        memory_type: str | None = None,
        path: str | None = None,
        meta: dict | None = None,
        folder_id: str | None = None,
        chat_id: str | None = None,
        db: AsyncSession | None = None,
    ) -> MemoryModel | None:
        """Persist a new memory entry and return the created model."""
        async with get_async_db_context(db) as db:
            now = int(time.time())
            record = Memory(
                id=str(uuid.uuid4()),
                user_id=user_id,
                type=self.normalize_memory_type(memory_type),
                path=path,
                folder_id=folder_id,
                chat_id=chat_id,
                content=content,
                meta=meta,
                created_at=now,
                updated_at=now,
            )
            db.add(record)
            await db.commit()
            return MemoryModel.model_validate(record) if record else None

    async def update_memory_by_id_and_user_id(
        self,
        id: str,
        user_id: str,
        content: str | None,
        memory_type: str | None = None,
        path: str | None = None,
        update_path: bool = False,
        meta: dict | None = None,
        db: AsyncSession | None = None,
    ) -> MemoryModel | None:
        async with get_async_db_context(db) as db:
            try:
                memory = await db.get(Memory, id)
                if not memory or memory.user_id != user_id:
                    return None

                if content is not None:
                    memory.content = content
                if memory_type is not None:
                    memory.type = self.normalize_memory_type(memory_type)
                if update_path:
                    memory.path = path
                if meta is not None:
                    memory.meta = {**(memory.meta or {}), **meta}
                memory.updated_at = int(time.time())

                await db.commit()
                return MemoryModel.model_validate(memory)
            except Exception:
                return None

    async def get_memories(self, db: AsyncSession | None = None) -> list[MemoryModel]:
        async with get_async_db_context(db) as db:
            try:
                result = await db.execute(select(Memory))
                memories = result.scalars().all()
                return [MemoryModel.model_validate(memory) for memory in memories]
            except Exception:
                return None

    async def get_memories_by_user_id(self, user_id: str, db: AsyncSession | None = None) -> list[MemoryModel]:
        """Everything the user added: their account memories and the ones they added to folders."""
        async with get_async_db_context(db) as db:
            try:
                result = await db.execute(select(Memory).filter_by(user_id=user_id))
                memories = result.scalars().all()
                return [MemoryModel.model_validate(memory) for memory in memories]
            except Exception:
                return None

    async def get_memories_by_folder_id(
        self, folder_id: str, db: AsyncSession | None = None
    ) -> list[MemoryUserResponse]:
        """The folder's memories, whoever added them."""
        return await self._get_memories_with_users(Memory.folder_id == folder_id, db=db)

    async def get_chat_memories(
        self,
        user_id: str,
        folder_id: str | None = None,
        folder_only: bool = False,
        db: AsyncSession | None = None,
        *,
        include_account: bool | None = None,
        folder_ids: list[str] | None = None,
        chat_id: str | None = None,
    ) -> list[MemoryUserResponse]:
        """What a chat can see: the account, folder and chat sources its memory policy enables.

        Folder memories belong to their folder, so they are included whoever added them; account and chat
        memories stay private to ``user_id``. ``folder_id``/``folder_only`` are the legacy two-source form;
        callers with a resolved policy pass ``include_account``, ``folder_ids`` (root to leaf) and ``chat_id``.
        """
        if include_account is None:
            include_account = not folder_only
        if folder_ids is None:
            folder_ids = [folder_id] if folder_id else []

        conditions = []
        if include_account:
            conditions.append(and_(Memory.user_id == user_id, Memory.folder_id.is_(None), Memory.chat_id.is_(None)))
        if folder_ids:
            conditions.append(and_(Memory.folder_id.in_(folder_ids), Memory.chat_id.is_(None)))
        if chat_id:
            conditions.append(and_(Memory.user_id == user_id, Memory.chat_id == chat_id))
        if not conditions:
            return []

        return await self._get_memories_with_users(or_(*conditions), db=db)

    async def _get_memories_with_users(self, condition, db: AsyncSession | None = None) -> list[MemoryUserResponse]:
        async with get_async_db_context(db) as db:
            result = await db.execute(
                select(Memory, User.name).outerjoin(User, User.id == Memory.user_id).filter(condition)
            )
            return [
                MemoryUserResponse(
                    **MemoryModel.model_validate(memory).model_dump(),
                    user=UserIdNameResponse(id=memory.user_id, name=name) if name is not None else None,
                )
                for memory, name in result.all()
            ]

    async def get_memory_by_id(self, id: str, db: AsyncSession | None = None) -> MemoryModel | None:
        async with get_async_db_context(db) as db:
            try:
                memory = await db.get(Memory, id)
                return MemoryModel.model_validate(memory) if memory else None
            except Exception:
                return None

    async def delete_memory_by_id(self, id: str, db: AsyncSession | None = None) -> bool:
        async with get_async_db_context(db) as db:
            try:
                await db.execute(delete(Memory).filter_by(id=id))
                await db.commit()

                return True

            except Exception:
                return False

    async def delete_memories_by_user_id(self, user_id: str, db: AsyncSession | None = None) -> bool:
        """Delete the user's account and chat memories. Memories they added to a folder stay with the folder."""
        async with get_async_db_context(db) as db:
            try:
                await db.execute(delete(Memory).filter_by(user_id=user_id, folder_id=None))
                await db.commit()

                return True
            except Exception:
                return False

    async def delete_memories_by_folder_ids(
        self, folder_ids: list[str], db: AsyncSession | None = None
    ) -> dict[str, list[str]]:
        """Delete folder-scoped memories for these folders; returns deleted ids by user, for the vector store."""
        async with get_async_db_context(db) as db:
            condition = and_(Memory.folder_id.in_(folder_ids), Memory.chat_id.is_(None))
            result = await db.execute(select(Memory.user_id, Memory.id).filter(condition))
            deleted: dict[str, list[str]] = {}
            for user_id, memory_id in result.all():
                deleted.setdefault(user_id, []).append(memory_id)
            if deleted:
                await db.execute(delete(Memory).filter(condition))
                await db.commit()
            return deleted

    async def delete_memories_by_chat_ids(
        self, chat_ids: list[str], db: AsyncSession | None = None
    ) -> dict[str, list[str]]:
        """Delete chat-scoped memories for these chats. Returns the deleted ids by user, for the vector store."""
        if not chat_ids:
            return {}
        async with get_async_db_context(db) as db:
            result = await db.execute(select(Memory.user_id, Memory.id).filter(Memory.chat_id.in_(chat_ids)))
            deleted: dict[str, list[str]] = {}
            for user_id, memory_id in result.all():
                deleted.setdefault(user_id, []).append(memory_id)
            if deleted:
                await db.execute(delete(Memory).filter(Memory.chat_id.in_(chat_ids)))
                await db.commit()
            return deleted

    async def delete_memory_by_id_and_user_id(self, id: str, user_id: str, db: AsyncSession | None = None) -> bool:
        async with get_async_db_context(db) as db:
            try:
                memory = await db.get(Memory, id)
                if not memory or memory.user_id != user_id:
                    return False

                await db.delete(memory)
                await db.commit()
                return True
            except Exception:
                return False

    async def apply_memory_operations(  # noqa: C901 - all scoped operations share one transaction
        self,
        user_id: str,
        operations: list[dict],
        folder_id: str | None = None,
        db: AsyncSession | None = None,
        visible_ids: set[str] | None = None,
        required_chat_id: str | None = None,
    ) -> list[dict]:
        """Apply memory operations, requiring and locking the chat a write belongs to when one is named.

        When ``visible_ids`` is given (policy-scoped writes), edits are limited to those memories.
        Otherwise folder memories change only with matching ``folder_id``, and account/chat memories
        only for their owner.
        """
        now = int(time.time())
        results: list[dict] = []

        async with self._write_lock(user_id), get_async_db_context(db) as db:
            # A no-op user-row update serializes writers across processes: row locks on server databases,
            # and the database write lock on SQLite. Hold it until the duplicate check and insert commit.
            from open_webui.models.users import User

            await db.execute(update(User).where(User.id == user_id).values(id=user_id))

            if required_chat_id:
                from open_webui.models.chats import Chat

                chat = await db.execute(select(Chat.id).where(Chat.id == required_chat_id).with_for_update())
                if chat.scalar_one_or_none() is None:
                    raise ValueError(f'Chat not found: {required_chat_id}')

            for operation in operations:
                action = operation.get('action')

                if action == 'add':
                    content = operation.get('content', '').strip()
                    memory_type = self.normalize_memory_type(operation.get('type'))
                    path = operation.get('path')
                    target_folder_id = operation['folder_id'] if 'folder_id' in operation else folder_id
                    chat_id = operation.get('chat_id')
                    # Folder memories are shared across the folder, so duplicates match whoever added them.
                    owner = {} if target_folder_id else {'user_id': user_id}
                    result = await db.execute(
                        select(Memory).filter_by(
                            content=content,
                            type=memory_type,
                            path=path,
                            folder_id=target_folder_id,
                            chat_id=chat_id,
                            **owner,
                        )
                    )
                    existing = result.scalars().first()
                    if existing:
                        results.append(
                            {
                                'action': action,
                                'status': 'skipped',
                                'memory': MemoryModel.model_validate(existing),
                                'reason': 'duplicate',
                            }
                        )
                        continue

                    memory = Memory(
                        id=str(uuid.uuid4()),
                        user_id=user_id,
                        type=memory_type,
                        path=path,
                        folder_id=target_folder_id,
                        chat_id=chat_id,
                        content=content,
                        meta=operation.get('meta'),
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(memory)
                    await db.flush()
                    results.append(
                        {'action': action, 'status': 'created', 'memory': MemoryModel.model_validate(memory)}
                    )

                elif action == 'replace':
                    memory_id = operation.get('id')
                    content = operation.get('content', '').strip()
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids, folder_id)

                    memory.content = content
                    if operation.get('type') is not None:
                        memory.type = self.normalize_memory_type(operation.get('type'))
                    if 'path' in operation:
                        memory.path = operation.get('path')
                    if operation.get('meta') is not None:
                        memory.meta = {**(memory.meta or {}), **operation.get('meta')}
                    memory.updated_at = now
                    await db.flush()
                    results.append(
                        {'action': action, 'status': 'updated', 'memory': MemoryModel.model_validate(memory)}
                    )

                elif action == 'move':
                    memory_id = operation.get('id')
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids, folder_id)

                    memory.path = operation.get('path')
                    if operation.get('meta') is not None:
                        memory.meta = {**(memory.meta or {}), **operation.get('meta')}
                    memory.updated_at = now
                    await db.flush()
                    results.append(
                        {'action': action, 'status': 'updated', 'memory': MemoryModel.model_validate(memory)}
                    )

                elif action == 'remove':
                    memory_id = operation.get('id')
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids, folder_id)

                    await db.delete(memory)
                    results.append({'action': action, 'status': 'deleted', 'id': memory_id, 'user_id': memory.user_id})

                else:
                    raise ValueError(f'Unsupported memory operation: {action}')

            await db.commit()

        return results


Memories = MemoriesTable()  # user memory registry
