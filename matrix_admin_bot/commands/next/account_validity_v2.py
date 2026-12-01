from datetime import datetime, timedelta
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


class AccountValidityCommandV2(UserRelatedCommand):
    KEYWORD = "account_validity"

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

        self.json_report["command"] = self.KEYWORD
        self.json_report.setdefault("summary", {})
        self.json_report["summary"].setdefault("success", 0)
        self.json_report["summary"].setdefault("failed", 0)
        self.json_report.setdefault("failed_users", "")

    async def account_validity(self, user_id: str, expiration_ts: int) -> bool:
        if get_server_name(user_id) != self.server_name:
            return True

        # Initialize report for user_id
        self.json_report.setdefault(user_id, {})
        self.json_report[user_id]["errors"] = []

        return await self.admin_client.update_account_validity(
            self.json_report, self.failed_user_ids, user_id, expiration_ts
        )

    @override
    async def simple_execute(self) -> bool:
        now_plus_6months_datetime = datetime.now() + timedelta(days=180)  # noqa: DTZ005
        now_plus_6months = round(now_plus_6months_datetime.timestamp() * 1000)
        for user_id in self.user_ids:
            await self.account_validity(user_id, now_plus_6months)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()

        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't lock the following users:",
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
                "You are about to set the account validity of the following users:",
                "",
                *[f"- {user_id}" for user_id in self.user_ids],
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return """
**Usage**:
`!account_validity <user1> [user2] ...`

**Purpose**:
Extends the validity period of user accounts.

**Effects**:
- Sets the account expiration timestamp to 180 days (6 months) from now

**Examples**:
- `!account_validity @user:example.com`
- `!account_validity @user1:example.com user2@example.com`
"""
