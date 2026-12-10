from typing import TYPE_CHECKING, Any, override

import structlog

from matrix_admin_bot import UserRelatedCommand
from matrix_admin_bot.admin_client import AdminClient
from matrix_command_bot.util import get_server_name

if TYPE_CHECKING:
    from collections.abc import Mapping

    from matrix_bot.bot import MatrixClient
    from nio import MatrixRoom, RoomMessage


logger = structlog.getLogger(__name__)


class UserCommandV2(UserRelatedCommand):
    KEYWORD = "user"

    def __init__(
        self,
        room: MatrixRoom,
        message: RoomMessage,
        matrix_client: MatrixClient,
        extra_config: Mapping[str, Any],
    ) -> None:
        super().__init__(room, message, matrix_client, self.KEYWORD, extra_config)
        self.admin_client: AdminClient = extra_config.get("admin_client")  # pyright: ignore[reportAttributeAccessIssue]
        self.failed_user_ids: list[str] = []

    async def user(self, user_id: str) -> bool:
        if get_server_name(user_id) != self.server_name:
            return True

        # Initialize report for user_id
        self.json_report.setdefault(user_id, {})
        self.json_report[user_id]["sessions"] = {}
        self.json_report[user_id]["errors"] = []

        # Get devices from the user in Synapse
        await self.admin_client.get_devices_from_synapse(self.json_report, user_id)

        # Get the user from the MAS with its localpart
        mas_user_id = await self.admin_client.get_mas_user_id(
            self.json_report, self.failed_user_ids, user_id
        )
        if mas_user_id is None:
            return False

        # Get all upstream OAuth links for the user
        links = await self.admin_client.find_upstream_oauth_links(
            self.json_report, self.failed_user_ids, mas_user_id, user_id
        )
        if links is None:
            return False

        # Attach the claims of the last upstream ID token to each link
        for link in links:
            claims = await self.admin_client.find_last_upstream_id_token_claims(
                self.json_report, self.failed_user_ids, link, user_id
            )
            link["last_upstream_id_token_claims"] = claims
        self.json_report[user_id]["upstream_oauth_links"] = links

        # Get all user emails
        params = {"filter[user]": mas_user_id}
        # `find_emails` has a side effect: it creates a "description" field in
        # json_report with the email information.
        # Since that's not very clear for the operator, another "emails" field
        # is created.
        # The data is duplicated in the "description" and "emails" fields.
        user_emails = await self.admin_client.find_emails(
            self.json_report, self.failed_user_ids, user_id, params
        )
        if user_emails is None:
            return False
        self.json_report[user_id]["emails"] = user_emails

        # Get sessions
        self.json_report[user_id][
            "sessions"
        ] = await self.admin_client.get_all_sessions(
            mas_user_id=mas_user_id, user_id=user_id
        )

        # Get expiration date
        await self.admin_client.get_expiration_date(self.json_report, user_id)

        # Get red list status
        await self.admin_client.get_red_list_status(self.json_report, user_id)

        # Get user info
        return await self.admin_client.get_user_from_synapse(
            self.json_report, self.failed_user_ids, user_id
        )

    @override
    async def simple_execute(self) -> bool:
        for user_id in self.user_ids:
            await self.user(user_id)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()

        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't get full information of the following users:",
                    "",
                    *[f"- {user_id}" for user_id in self.failed_user_ids],
                ]
            )
            await self.matrix_client.send_markdown_message(
                self.room.room_id,
                text,
                reply_to=self.message.event_id,
                thread_root=self.message.event_id,
            )

        return not self.failed_user_ids

    @property
    @override
    def confirm_message(self) -> str | None:
        return "\n".join(
            [
                "You are about to get information of the following users:",
                "",
                *[f"- {user_id}" for user_id in self.user_ids],
                "",
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return """
**Usage**:
`!user <user1> [user2] ...`

**Purpose**:
Get sessions and information on users.

**Effects**:
- Reports all sessions (devices)
- Reports general information
- Reports upstream OAuth links, with the claims of the last upstream ID
  token of each link
- Reports user emails

**Examples**:
- `!user @user:example.com`
- `!user @user1:example.com @user2:example.com`
"""
