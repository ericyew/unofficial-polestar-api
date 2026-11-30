"""Charge now service — override the charge timer, resume it, and read which applies."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from .. import grpc as grpc_call
from ..codec import decode
from ..models.charging import ChargeOverride, ChargeOverrideReplyStatus
from ..models.common import ResponseStatusCode
from .chronos import wrap_chronos

_STREAM_TIMEOUT = 10.0

if TYPE_CHECKING:
    from ..connection import GrpcConnection


class ChargeNowServiceClient:
    def __init__(self, connection: GrpcConnection, vin: str) -> None:
        self._connection = connection
        self._vin = vin
        self.last_reply_status: ChargeOverrideReplyStatus | None = None

    @property
    def _svc(self) -> str:
        return self._connection.backend.charge_now_svc

    async def _call(self, method: str) -> int:
        """Call a charge now method. Returns response status code."""
        self.last_reply_status = None
        metadata = await self._connection.get_metadata(self._vin)
        metadata["vin"] = self._vin
        data = await grpc_call.unary_unary(
            self._connection.channel, f"{self._svc}/{method}",
            wrap_chronos(self._vin), metadata=metadata,
        )
        # Start/StopOverrideChargeTimerResponse is a single field: 1 = status,
        # using the chronos ResponseStatus enum (UNKNOWN_ERROR 0, SUCCESS 1,
        # VALIDATION_ERROR 2, INTERNAL_ERROR 3, NOT_FOUND 4) on both C3 and PCCS.
        # That enum is not ResponseStatusCode (where 2 means WARNING and counts
        # as success), so map it: only SUCCESS succeeds, everything else is an error.
        status = decode(data, {1: ("status", "int32")}).get("status")
        if not isinstance(status, int):
            self.last_reply_status = ChargeOverrideReplyStatus.UNKNOWN_ERROR
            return ResponseStatusCode.UNDEFINED
        try:
            self.last_reply_status = ChargeOverrideReplyStatus(status)
        except ValueError:
            self.last_reply_status = ChargeOverrideReplyStatus.UNKNOWN_ERROR
        if status == ChargeOverrideReplyStatus.SUCCESS:
            return ResponseStatusCode.SUCCESS
        return ResponseStatusCode.ERROR

    async def get(self) -> ChargeOverride | None:
        """Read the override state; None if the server sends nothing in time."""
        metadata = await self._connection.get_metadata(self._vin)
        metadata["vin"] = self._vin
        data = None
        try:
            async with asyncio.timeout(_STREAM_TIMEOUT):
                async for data in grpc_call.unary_stream(
                    self._connection.channel, f"{self._svc}/GetEnabledOverrideChargeTimerActionStream",
                    wrap_chronos(self._vin), metadata=metadata,
                ):
                    break
        except TimeoutError:
            pass
        if data is None:
            return None
        return ChargeOverride.from_bytes(data)

    async def start(self) -> int:
        """Start charging now (override timer). Returns status code."""
        return await self._call("StartOverrideChargeTimer")

    async def stop(self) -> int:
        """Stop charge now override. Returns status code."""
        return await self._call("StopOverrideChargeTimer")
