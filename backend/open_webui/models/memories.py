"""Long-term memory storage for per-user context recall."""

from __future__ import annotations

import asyncio
import time
import uuid
import weakref
from typing import Literal

from open_webui.internal.db import Base, get_async_db_context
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
    # Scope: account memories leave both null, folder memories set folder_id, chat memories set chat_id.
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


async def _memory_in_scope(db: AsyncSession, memory_id: str, user_id: str, visible_ids: set[str] | None) -> Memory:
    """The user's memory with this id; with ``visible_ids``, only when the chat may see it."""
    memory = await db.get(Memory, memory_id)
    if not memory or memory.user_id != user_id or (visible_ids is not None and memory_id not in visible_ids):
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
        async with get_async_db_context(db) as db:
            try:
                result = await db.execute(select(Memory).filter_by(user_id=user_id))
                memories = result.scalars().all()
                return [MemoryModel.model_validate(memory) for memory in memories]
            except Exception:
                return None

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
    ) -> list[MemoryModel]:
        """What a chat can see: the account, folder and chat sources its memory policy enables.

        ``folder_id``/``folder_only`` are the legacy two-source form; callers with a resolved policy pass
        ``include_account``, ``folder_ids`` (root to leaf) and ``chat_id`` instead.
        """
        if include_account is None:
            include_account = not folder_only
        if folder_ids is None:
            folder_ids = [folder_id] if folder_id else []

        conditions = []
        if include_account:
            conditions.append(and_(Memory.folder_id.is_(None), Memory.chat_id.is_(None)))
        if folder_ids:
            conditions.append(and_(Memory.folder_id.in_(folder_ids), Memory.chat_id.is_(None)))
        if chat_id:
            conditions.append(Memory.chat_id == chat_id)
        if not conditions:
            return []

        async with get_async_db_context(db) as db:
            result = await db.execute(select(Memory).filter(Memory.user_id == user_id, or_(*conditions)))
            return [MemoryModel.model_validate(memory) for memory in result.scalars().all()]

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
        async with get_async_db_context(db) as db:
            try:
                await db.execute(delete(Memory).filter_by(user_id=user_id))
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
        db: AsyncSession | None = None,
        visible_ids: set[str] | None = None,
        required_chat_id: str | None = None,
    ) -> list[dict]:
        """Apply memory operations, requiring and locking the chat a write belongs to when one is named."""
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
                    folder_id = operation.get('folder_id')
                    chat_id = operation.get('chat_id')
                    result = await db.execute(
                        select(Memory).filter_by(
                            user_id=user_id,
                            content=content,
                            type=memory_type,
                            path=path,
                            folder_id=folder_id,
                            chat_id=chat_id,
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
                        folder_id=folder_id,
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
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids)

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
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids)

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
                    memory = await _memory_in_scope(db, memory_id, user_id, visible_ids)

                    await db.delete(memory)
                    results.append({'action': action, 'status': 'deleted', 'id': memory_id})

                else:
                    raise ValueError(f'Unsupported memory operation: {action}')

            await db.commit()

        return results


Memories = MemoriesTable()  # user memory registry
