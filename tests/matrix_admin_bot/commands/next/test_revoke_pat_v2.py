from typing import TYPE_CHECKING, Any

import pytest
from nio import MatrixRoom

from matrix_admin_bot.commands.next.revoke_pat_v2 import parse_revoke_pat_args
from tests.helper import (
    USER1_ID,
    OkValidator,
    check_requests_sent,
    create_fake_admin_bot,
)
from tests.matrix_admin_bot.commands.next import (
    PERSONAL_SESSION,
    PERSONAL_SESSIONS_LIST,
    USER,
    assert_non_local_user_rejected,
    mock_requests,
    mock_response_error,
    mock_response_with_json,
)

if TYPE_CHECKING:
    from unittest.mock import Mock

PAT_ID = "01FSHN9AG0CJ6AC5HQ9X6H4RP6"
COMMAND = "!revoke_pat @user_to_reset:example.org 'CI/CD Pipeline Token'"


@pytest.mark.parametrize(
    ("command_text", "expected"),
    [
        ("user@domain 'Bot for MTE'", ("user@domain", "Bot for MTE")),
        ("user@domain ‘Bot for MTE’", ("user@domain", "Bot for MTE")),  # noqa: RUF001
        ("", None),
        ("user@domain", None),
        ("user@domain 'Bot for MTE", None),
        ("user@domain Bot for MTE", None),
        ("user@domain ''", None),
    ],
)
def test_parse_revoke_pat_args(
    command_text: str, expected: tuple[str, str] | None
) -> None:
    assert parse_revoke_pat_args(command_text) == expected


def mock_mas_routes(sessions: Mock, revoke: Mock) -> Any:
    return mock_requests(
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
        ("GET", "/api/admin/v1/personal-sessions", sessions),
        ("POST", "/revoke", revoke),
    )


@pytest.mark.asyncio
async def test_revoke_pat() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes(
        mock_response_with_json(PERSONAL_SESSIONS_LIST),
        mock_response_with_json(PERSONAL_SESSION),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(room, USER1_ID, COMMAND)

    mocked_matrix_client.check_sent_report()

    # 1 call to get the mas user id on MAS
    # 1 call to list the PATs
    # 1 call to revoke the matching PAT only
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username",
        "/personal-sessions",
        f"/personal-sessions/{PAT_ID}/revoke",
    )

    t.cancel()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sessions", "revoke"),
    [
        # Listing fails
        (mock_response_error(500, "Error"), mock_response_with_json({})),
        # No PAT with this name
        (mock_response_with_json({"data": []}), mock_response_with_json({})),
        # Revocation fails
        (
            mock_response_with_json(PERSONAL_SESSIONS_LIST),
            mock_response_error(500, "Error"),
        ),
    ],
)
async def test_failed_revoke_pat(sessions: Mock, revoke: Mock) -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes(
        sessions, revoke
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(room, USER1_ID, COMMAND)

    mocked_matrix_client.check_sent_message("Couldn't revoke the PAT")

    t.cancel()


@pytest.mark.asyncio
async def test_non_local_user_revoke_pat() -> None:
    await assert_non_local_user_rejected(
        "!revoke_pat @user_to_reset:example2.org 'Bot for MTE'"
    )


@pytest.mark.asyncio
async def test_revoke_pat_unknown_name_revokes_nothing() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes(
        mock_response_with_json(PERSONAL_SESSIONS_LIST),
        mock_response_with_json(PERSONAL_SESSION),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    # The user has active PATs, but none with this name
    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!revoke_pat @user_to_reset:example.org 'CI/CD Pipeline Tokn'"
    )

    # 1 call to get the mas user id on MAS
    # 1 call to list the PATs
    # no call to revoke
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username",
        "/personal-sessions",
    )
    mocked_matrix_client.check_sent_message("Couldn't revoke the PAT")

    t.cancel()


@pytest.mark.asyncio
async def test_revoke_all_pats() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes(
        mock_response_with_json(PERSONAL_SESSIONS_LIST),
        mock_response_with_json(PERSONAL_SESSION),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!revoke_pat @user_to_reset:example.org all"
    )

    mocked_matrix_client.check_sent_report()

    # 1 call to get the mas user id
    # 1 to list the PATs
    # 3 per PAT to revoke
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username",
        "/personal-sessions",
        "/personal-sessions/01FSHN9AG0AJ6AC5HQ9X6H4RP4/revoke",
        "/personal-sessions/01FSHN9AG0BJ6AC5HQ9X6H4RP5/revoke",
        "/personal-sessions/01FSHN9AG0CJ6AC5HQ9X6H4RP6/revoke",
    )

    t.cancel()
