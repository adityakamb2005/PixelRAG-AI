"""Reservation interleavings as explicit fixtures, not concurrent SQL evidence."""
import json
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from pixelrag_api.errors import APIError
from pixelrag_api.repository import Repository


def repository_fixture(rows):
    connection, pool = MagicMock(), MagicMock()
    connection.fetchrow = AsyncMock(side_effect=rows)
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=connection)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    connection.transaction.return_value.__aenter__ = AsyncMock()
    connection.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    return Repository(pool), connection


@pytest.mark.parametrize("operation", ["upload_document", "create_message"])
async def test_expired_row_disappearing_before_replay_requires_new_reservation(operation):
    repo, connection = repository_fixture([None, None, {"id": uuid4()}])
    owner, key = uuid4(), uuid4()
    resources = {"document_id": str(uuid4())}
    assert await repo.reserve(owner, operation, key, "a" * 64, resources) is None
    assert connection.fetchrow.await_count == 3
    calls = connection.fetchrow.await_args_list
    assert calls[0].args[1:] == calls[2].args[1:] == (owner, operation, key, "a" * 64, json.dumps(resources, separators=(",", ":")))
    assert calls[1].args[1:] == (owner, operation, key)
    assert connection.transaction.return_value.__aenter__.await_count == 2


@pytest.mark.parametrize("status", ["completed", "failed", "in_progress"])
async def test_replacement_reservation_still_enforces_existing_replay_and_active_rules(status):
    body = {"cached": "safe fixture"} if status == "completed" else {
        "error": {"code": "not_found", "message": "Resource not found.", "retryable": False}}
    row = {"request_sha256": "a" * 64, "status": status, "response_status": 200 if status == "completed" else 404,
           "response_body": json.dumps(body)}
    repo, connection = repository_fixture([None, None, None, row])
    if status == "completed":
        assert await repo.reserve(uuid4(), "upload_document", uuid4(), "a" * 64, {}) == body
    else:
        with pytest.raises(APIError) as error:
            await repo.reserve(uuid4(), "upload_document", uuid4(), "a" * 64, {})
        assert error.value.status == (409 if status == "in_progress" else 404)
    assert connection.fetchrow.await_count == 4


async def test_replacement_reservation_cannot_take_over_another_payload():
    row = {"request_sha256": "b" * 64, "status": "completed"}
    repo, connection = repository_fixture([None, None, None, row])
    with pytest.raises(APIError) as error:
        await repo.reserve(uuid4(), "create_message", uuid4(), "a" * 64, {})
    assert error.value.status == 409 and not error.value.retryable
    assert connection.fetchrow.await_count == 4


async def test_repeated_expiry_interleaving_is_bounded_and_fails_closed():
    repo, connection = repository_fixture([None] * 6)
    with pytest.raises(APIError) as error:
        await repo.reserve(uuid4(), "upload_document", uuid4(), "a" * 64, {})
    assert error.value.status == 409 and error.value.code == "conflict" and error.value.retryable
    assert connection.fetchrow.await_count == 6
    assert connection.transaction.return_value.__aenter__.await_count == 3
