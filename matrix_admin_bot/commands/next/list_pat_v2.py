from typing import TYPE_CHECKING, Any, override

from matrix_admin_bot import UserRelatedCommand
from matrix_admin_bot.admin_client import AdminClient
from matrix_command_bot.util import get_server_name

if TYPE_CHECKING:
    from collections.abc import Mapping

    from matrix_bot.bot import MatrixClient
    from nio import MatrixRoom, RoomMessage


class ListPATCommandV2(UserRelatedCommand):
    KEYWORD = "list_pat"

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

    async def list_pat(self, user_id: str) -> bool:
        if get_server_name(user_id) != self.server_name:
            return True

        # Initialize report for user_id
        self.json_report.setdefault(user_id, {})
        self.json_report[user_id]["errors"] = []

        # Get the user from the MAS with its localpart
        mas_user_id = await self.admin_client.get_mas_user_id(
            self.json_report, self.failed_user_ids, user_id
        )
        if mas_user_id is None:
            return False

        # Get the active PATs of the user
        try:
            sessions = await self.admin_client.get_personal_sessions(
                mas_user_id, user_id
            )
        except RuntimeError as e:
            self.json_report[user_id]["errors"].append({"error": str(e)})
            self.failed_user_ids.append(user_id)
            return False

        self.json_report[user_id]["personal_sessions"] = sessions
        return True

    @override
    async def simple_execute(self) -> bool:
        for user_id in self.user_ids:
            await self.list_pat(user_id)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()

        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't list the PATs of the following users:",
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
                "You are about to list the PATs of the following users:",
                "",
                *[f"- {user_id}" for user_id in self.user_ids],
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return f"""
**Usage**:
`!{self.KEYWORD} <email/user_id> <email2/user_id2> ...`

**Purpose**:
List the active PATs of users.

**Examples**:
- `!{self.KEYWORD} user@domain`
- `!{self.KEYWORD} @user1:example.com @user2:example.com`
"""
