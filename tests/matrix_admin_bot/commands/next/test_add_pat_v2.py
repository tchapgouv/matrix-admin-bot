from typing import Any
from unittest.mock import AsyncMock

import pytest
from nio import MatrixRoom

from matrix_admin_bot.commands.next.add_pat_v2 import (
    DEFAULT_SCOPE,
    parse_add_pat_args,
)
from tests.helper import (
    USER1_ID,
    OkValidator,
    check_requests_sent,
    create_fake_admin_bot,
    find_request,
)
from tests.matrix_admin_bot.commands.next import (
    PERSONAL_SESSION,
    USER,
    assert_non_local_user_rejected,
    mock_requests,
    mock_response_error,
    mock_response_with_json,
)

ADMIN_SCOPES = f"urn:mas:admin {DEFAULT_SCOPE} urn:synapse:admin:*"


@pytest.mark.parametrize(
    ("command_text", "expected"),
    [
        (
            "@user-domain:homeserver",
            (
                "@user-domain:homeserver",
                "@user-domain:homeserver-pat",
                DEFAULT_SCOPE,
                None,
            ),
        ),
        ("user@domain", ("user@domain", "user@domain-pat", DEFAULT_SCOPE, None)),
        (
            f"user@domain 'Bot for MTE' '{DEFAULT_SCOPE}'",
            ("user@domain", "Bot for MTE", DEFAULT_SCOPE, None),
        ),
        (
            f"user@domain 'Test-e2e-CI' '{ADMIN_SCOPES}'",
            ("user@domain", "Test-e2e-CI", ADMIN_SCOPES, None),
        ),
        (
            "user@domain ‘Bot for MTE’",  # noqa: RUF001
            ("user@domain", "Bot for MTE", DEFAULT_SCOPE, None),
        ),
        (
            f"user@domain 'CI' '{DEFAULT_SCOPE}' 3600",
            ("user@domain", "CI", DEFAULT_SCOPE, 3600),
        ),
        (f"user@domain 'CI' '{DEFAULT_SCOPE}' 0", None),
        (f"user@domain 'CI' '{DEFAULT_SCOPE}' 1d", None),
        (f"user@domain 'CI' '{DEFAULT_SCOPE}' 3600 extra", None),
        ("", None),
        ("user@domain 'Bot for MTE", None),
        ("user@domain Bot for MTE", None),
        ("user@domain ''", None),
    ],
)
def test_parse_add_pat_args(
    command_text: str, expected: tuple[str, str, str, int | None] | None
) -> None:
    assert parse_add_pat_args(command_text) == expected


def mock_mas_routes() -> Any:
    return mock_requests(
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
        (
            "POST",
            "/api/admin/v1/personal-sessions",
            mock_response_with_json(PERSONAL_SESSION),
        ),
    )


@pytest.mark.asyncio
async def test_add_pat() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes()

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room,
        USER1_ID,
        f"!add_pat @user_to_reset:example.org 'Test-e2e-CI' '{ADMIN_SCOPES}'",
    )

    mocked_matrix_client.check_sent_report()

    request = find_request(
        mocked_matrix_client.client_session, "POST", "/personal-sessions"
    )
    assert request.kwargs["json"] == {
        "actor_user_id": USER["data"]["id"],
        "human_name": "Test-e2e-CI",
        "scope": ADMIN_SCOPES,
    }
    # 1 call to get the mas user id on MAS
    # 1 call to create the PAT
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username",
        "/personal-sessions",
    )

    t.cancel()


@pytest.mark.asyncio
async def test_add_pat_with_email() -> None:
    transform = AsyncMock(return_value=["@user_to_reset:example.org"])
    mocked_matrix_client, _, t = await create_fake_admin_bot(
        validator=OkValidator(), transform_cmd_input_fct=transform
    )
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes()

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!add_pat user_to_reset@example.org"
    )

    mocked_matrix_client.check_sent_report()
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username/user_to_reset",
        "/personal-sessions",
    )

    t.cancel()


@pytest.mark.asyncio
@pytest.mark.parametrize("failing_method", ["GET", "POST"])
async def test_failed_add_pat(failing_method: str) -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_requests(
        (
            failing_method,
            "/api/admin/v1/",
            mock_response_error(404, "Not found"),
        ),
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!add_pat @user_to_reset:example.org"
    )

    mocked_matrix_client.check_sent_message("Couldn't create a PAT")

    t.cancel()


@pytest.mark.asyncio
async def test_non_local_user_add_pat() -> None:
    await assert_non_local_user_rejected("!add_pat @user_to_reset:example2.org")


@pytest.mark.asyncio
async def test_add_pat_with_expires_in() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_mas_routes()

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room,
        USER1_ID,
        f"!add_pat @user_to_reset:example.org 'CI' '{DEFAULT_SCOPE}' 3600",
    )

    request = find_request(
        mocked_matrix_client.client_session, "POST", "/personal-sessions"
    )
    assert request.kwargs["json"]["expires_in"] == 3600

    t.cancel()
