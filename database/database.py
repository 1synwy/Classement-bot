import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from .migrations import MIGRATIONS


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.connection = await aiosqlite.connect(self.path)
        await self.connection.execute("PRAGMA journal_mode=WAL")
        await self.connection.execute("PRAGMA foreign_keys=ON")
        await self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.row_factory = sqlite3.Row

    async def migrate(self) -> None:
        if self.connection is None:
            await self.connect()
        await self.connection.execute(
            "CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY)"
        )
        for version, statements in MIGRATIONS:
            exists = await self.connection.execute_fetchall(
                "SELECT 1 FROM migrations WHERE version=?", (version,)
            )
            if exists:
                continue
            await self.connection.execute("BEGIN")
            try:
                for statement in statements:
                    await self.connection.execute(statement)
                await self.connection.execute(
                    "INSERT INTO migrations(version) VALUES (?)", (version,)
                )
                await self.connection.commit()
            except Exception:
                await self.connection.rollback()
                raise

    async def execute(self, sql: str, parameters=()) -> None:
        await self.connection.execute(sql, parameters)
        await self.connection.commit()

    async def fetchone(self, sql: str, parameters=()):
        async with self.connection.execute(sql, parameters) as cursor:
            return await cursor.fetchone()

    async def fetchall(self, sql: str, parameters=()):
        return await self.connection.execute_fetchall(sql, parameters)

    @asynccontextmanager
    async def transaction(self):
        async with aiosqlite.connect(self.path) as connection:
            connection.row_factory = sqlite3.Row
            await connection.execute("PRAGMA foreign_keys=ON")
            await connection.execute("PRAGMA busy_timeout=5000")
            await connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise

    async def close(self) -> None:
        if self.connection:
            await self.connection.close()
