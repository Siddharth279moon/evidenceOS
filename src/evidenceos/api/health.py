from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

import boto3
import httpx
import psycopg
from pydantic import BaseModel
from redis.asyncio import Redis

from evidenceos.config import Settings


class LiveResponse(BaseModel):
    status: Literal["alive"] = "alive"


class DependencyStatus(BaseModel):
    name: str
    status: Literal["available", "unavailable"]
    detail: str


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    dependencies: list[DependencyStatus]


class ReadinessChecker(Protocol):
    async def check(self) -> list[DependencyStatus]: ...


class SystemReadinessChecker:
    """Bounded, non-sensitive checks for dependencies required by the API."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._timeout = settings.dependency_timeout_seconds

    async def check(self) -> list[DependencyStatus]:
        checks = (
            self._bounded("postgres", self._check_postgres),
            self._bounded("redis", self._check_redis),
            self._bounded(
                "object_storage" if self._settings.object_storage_endpoint_url is None else "minio",
                self._check_s3
                if self._settings.object_storage_endpoint_url is None
                else self._check_minio,
            ),
        )
        return list(await asyncio.gather(*checks))

    async def _bounded(
        self,
        name: str,
        operation: Callable[[], Awaitable[str]],
    ) -> DependencyStatus:
        try:
            detail = await asyncio.wait_for(operation(), timeout=self._timeout)
        except TimeoutError:
            return DependencyStatus(name=name, status="unavailable", detail="check timed out")
        except Exception:
            return DependencyStatus(name=name, status="unavailable", detail="connection failed")
        return DependencyStatus(name=name, status="available", detail=detail)

    async def _check_postgres(self) -> str:
        return await asyncio.to_thread(self._check_postgres_sync)

    def _check_postgres_sync(self) -> str:
        dsn = self._settings.postgres_dsn.get_secret_value()
        connect_timeout = max(1, math.ceil(self._timeout))
        with (
            psycopg.connect(
                dsn,
                connect_timeout=connect_timeout,
            ) as connection,
            connection.cursor() as cursor,
        ):
            cursor.execute("SELECT 1")
            cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            if cursor.fetchone() is None:
                raise RuntimeError("required extension unavailable")
        return "reachable; pgvector available"

    async def _check_redis(self) -> str:
        client = Redis.from_url(str(self._settings.redis_url), socket_timeout=self._timeout)
        try:
            if not await client.ping():
                raise RuntimeError("ping failed")
        finally:
            await client.aclose()
        return "reachable"

    async def _check_minio(self) -> str:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(str(self._settings.minio_health_url))
            response.raise_for_status()
        return "reachable"

    async def _check_s3(self) -> str:
        return await asyncio.to_thread(self._check_s3_sync)

    def _check_s3_sync(self) -> str:
        boto3.client("s3", region_name=self._settings.object_storage_region).head_bucket(
            Bucket=self._settings.object_storage_bucket
        )
        return "reachable"
