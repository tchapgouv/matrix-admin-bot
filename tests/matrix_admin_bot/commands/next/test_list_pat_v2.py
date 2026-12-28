import pytest
from nio import MatrixRoom

from tests.helper import (
    USER1_ID,
    OkValidator,
    check_requests_sent,
    create_fake_admin_bot,
    find_request,
)
from tests.matrix_admin_bot.commands.next import (
    PERSONAL_SESSIONS_LIST,
    USER,
    assert_non_local_user_rejected,
    mock_requests,
    mock_response_error,
    mock_response_with_json,
)


@pytest.mark.asyncio
async def test_list_pat() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_requests(
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
        (
            "GET",
            "/api/admin/v1/personal-sessions",
            mock_response_with_json(PERSONAL_SESSIONS_LIST),
        ),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!list_pat @user_to_reset:example.org"
    )

    mocked_matrix_client.check_sent_report()

    request = find_request(
        mocked_matrix_client.client_session, "GET", "/personal-sessions"
    )
    assert request.kwargs["params"]["filter[actor_user]"] == USER["data"]["id"]
    assert request.kwargs["params"]["filter[status]"] == "active"
    # 1 call to get the mas user id on MAS
    # 1 call to list the PATs
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/users/by-username",
        "/personal-sessions",
    )

    t.cancel()


@pytest.mark.asyncio
async def test_list_all_pat() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_requests(
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
        (
            "GET",
            "/api/admin/v1/personal-sessions",
            mock_response_with_json(PERSONAL_SESSIONS_LIST),
        ),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(room, USER1_ID, "!list_pat all")

    mocked_matrix_client.check_sent_report()

    request = find_request(
        mocked_matrix_client.client_session, "GET", "/personal-sessions"
    )
    assert "filter[actor_user]" not in request.kwargs["params"]
    assert request.kwargs["params"]["filter[status]"] == "active"
    # 1 call to get the mas user id on MAS
    # 1 call to list the PATs
    check_requests_sent(
        mocked_matrix_client.client_session,
        "/personal-sessions",
    )

    t.cancel()


@pytest.mark.asyncio
async def test_failed_list_pat() -> None:
    mocked_matrix_client, _, t = await create_fake_admin_bot(validator=OkValidator())
    mocked_matrix_client.client_session.request.side_effect = mock_requests(
        ("GET", "/api/admin/v1/users/by-username", mock_response_with_json(USER)),
        (
            "GET",
            "/api/admin/v1/personal-sessions",
            mock_response_error(500, "Error"),
        ),
    )

    room = MatrixRoom("!roomid:example.org", USER1_ID)

    await mocked_matrix_client.fake_synced_text_message(
        room, USER1_ID, "!list_pat @user_to_reset:example.org"
    )

    mocked_matrix_client.check_sent_message("Couldn't list the PATs")

    t.cancel()


@pytest.mark.asyncio
async def test_non_local_user_list_pat() -> None:
    await assert_non_local_user_rejected("!list_pat @user_to_reset:example2.org")
