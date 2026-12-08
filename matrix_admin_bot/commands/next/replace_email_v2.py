from typing import TYPE_CHECKING, Any, override

import structlog

from matrix_admin_bot import UserRelatedCommand
from matrix_admin_bot.admin_client import AdminClient
from matrix_admin_bot.commands.next.base.upstream_oauth_links import (
    find_and_remove_upstream_oauth_links,
    remove_external_ids_matching_links,
)
from matrix_command_bot.util import get_server_name, is_local_user

if TYPE_CHECKING:
    from collections.abc import Mapping

    from matrix_bot.bot import MatrixClient
    from nio import MatrixRoom, RoomMessage

logger = structlog.getLogger(__name__)


class ReplaceEmailCommandV2(UserRelatedCommand):
    KEYWORD = "replace_email"

    def __init__(
        self,
        room: MatrixRoom,
        message: RoomMessage,
        matrix_client: MatrixClient,
        extra_config: Mapping[str, Any],
    ) -> None:
        super().__init__(room, message, matrix_client, self.KEYWORD, extra_config)
        self.transform_cmd_input_fct = None
        self.admin_client: AdminClient = extra_config.get("admin_client")  # pyright: ignore[reportAttributeAccessIssue]
        self.failed_user_ids: list[str] = []
        self.user_id: str | None = None
        self.email: str | None = None

    async def replace_email(self, user_id: str, email: str) -> bool:
        if get_server_name(user_id) != self.server_name:
            return True

        # Initialize report for user_id
        self.json_report.setdefault(user_id, {})
        self.json_report[user_id]["errors"] = []

        is_email_valid, error_message = await self.admin_client.is_email_valid(
            self.server_name, email
        )
        if not is_email_valid:
            self.json_report[user_id]["errors"] = error_message
            self.failed_user_ids.append(user_id)
            return False

        # Get the user from the MAS with its localpart
        mas_user_id = await self.admin_client.get_mas_user_id(
            self.json_report, self.failed_user_ids, user_id
        )
        if mas_user_id is None:
            return False

        params = {"filter[user]": mas_user_id}

        # Get user emails
        user_emails = await self.admin_client.find_emails(
            self.json_report, self.failed_user_ids, user_id, params
        )

        # Remove all emails for the user
        if user_emails:
            for user_email in user_emails:
                user_email_id = user_email["id"]
                old_email = user_email["attributes"]["email"]
                result = await self.admin_client.remove_email(
                    self.json_report, self.failed_user_ids, user_email_id, user_id
                )
                if result:
                    self.json_report[user_id]["description"] = (
                        f"{old_email} has been removed"
                    )

        # Add email for the user
        email_added = await self.admin_client.add_email(
            self.json_report, self.failed_user_ids, mas_user_id, user_id, email
        )
        if not email_added:
            return False

        # The email has been replaced: remove all upstream OAuth links
        result = await find_and_remove_upstream_oauth_links(
            self.admin_client,
            self.json_report,
            self.failed_user_ids,
            mas_user_id,
            user_id,
        )
        if result is None:
            return False

        links, removed_links = result
        if links:
            # Remove external ids matching the removed links on synapse
            await remove_external_ids_matching_links(
                self.admin_client,
                self.json_report,
                self.failed_user_ids,
                links,
                user_id,
            )
            self.json_report[user_id]["description"] = (
                f"{removed_links} upstream OAuth link(s) removed"
            )
        return removed_links == len(links)

    @override
    async def simple_execute(self) -> bool:
        if self.user_id is None or self.email is None:
            return False

        await self.replace_email(self.user_id, self.email)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()
        logger.info(self.json_report)
        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't replace email of the following users:",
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

    @override
    async def should_execute(self) -> bool:
        args = self.command_text.split()
        if len(args) != 2:
            return False

        self.user_id = args[0]
        # TODO: validate user_id
        self.email = args[1]
        # TODO: validate email
        return is_local_user(self.user_id, self.server_name)

    @property
    @override
    def confirm_message(self) -> str | None:
        return "\n".join(
            [
                "You are about to replace an email to user:",
                "",
                *[f"- {self.user_id}"],
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return """
**Usage**:
`!replace_email @user1 user1@domain.tld`

**Purpose**:
Replace an email for a user.

**Effects**:
- Remove all existing emails and add a new email for a user
- Remove all upstream OAuth links of the user and their associated external
  ids on Synapse

**Examples**:
- `!replace_email @user-domain.tld:example.com user@domain.tld`
"""
