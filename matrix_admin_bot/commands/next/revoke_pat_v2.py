import shlex
from typing import TYPE_CHECKING, Any, override

import structlog

from matrix_admin_bot import UserRelatedCommand
from matrix_admin_bot.admin_client import AdminClient
from matrix_admin_bot.commands.next.add_pat_v2 import TYPOGRAPHIC_QUOTES
from matrix_command_bot.util import get_server_name, is_local_user

if TYPE_CHECKING:
    from collections.abc import Mapping

    from matrix_bot.bot import MatrixClient
    from nio import MatrixRoom, RoomMessage

logger = structlog.getLogger(__name__)


def parse_revoke_pat_args(command_text: str) -> tuple[str, str] | None:
    try:
        args = shlex.split(TYPOGRAPHIC_QUOTES.sub("'", command_text))
    except ValueError:
        logger.warning(
            "Cannot parse arguments - Check if quotes are closed: %s", command_text
        )
        return None
    if len(args) != 2 or not all(arg.strip() for arg in args):
        logger.warning(
            "Cannot parse arguments - Expected a user and a name: %s", command_text
        )
        return None

    user, pat_name = args
    return user, pat_name


class RevokePATCommandV2(UserRelatedCommand):
    KEYWORD = "revoke_pat"

    def __init__(
        self,
        room: MatrixRoom,
        message: RoomMessage,
        matrix_client: MatrixClient,
        extra_config: Mapping[str, Any],
    ) -> None:
        super().__init__(room, message, matrix_client, self.KEYWORD, extra_config)
        self.admin_client: AdminClient = extra_config.get("admin_client")  # pyright: ignore[reportAttributeAccessIssue]
        self.user_id: str | None = None
        self.pat_name = ""
        self.failed_user_ids: list[str] = []
        self.is_all = False

    async def revoke_pat(self, user_id: str, pat_name: str) -> bool:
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

        if len(sessions) == 0:
            self.json_report[user_id]["errors"].append({"error": "No sessions found"})
            self.failed_user_ids.append(user_id)
            return False

        if pat_name == "all":
            # Get all sessions attached to the user
            selected_sessions = sessions
        else:
            # Get all sessions matching the PAT name
            selected_sessions = [
                session
                for session in sessions
                if session["attributes"]["human_name"] == pat_name
            ]
        if not selected_sessions:
            self.json_report[user_id]["errors"].append(
                {"error": f"No active PAT named {pat_name}"}
            )
            self.failed_user_ids.append(user_id)
            return False

        results = [
            await self.admin_client.revoke_pat(
                self.json_report, self.failed_user_ids, session["id"], user_id
            )
            for session in selected_sessions
        ]
        return all(results)

    @override
    async def should_execute(self) -> bool:
        args = parse_revoke_pat_args(self.command_text)
        if args is None:
            return False

        user_id, self.pat_name = args
        # we try to transform email -> mxid
        if self.transform_cmd_input_fct:
            [user_id] = await self.transform_cmd_input_fct(self.__class__, [user_id])

        if not is_local_user(user_id, self.server_name):
            return False

        if self.pat_name == "all":
            self.is_all = True

        self.user_id = user_id
        return True

    @override
    async def simple_execute(self) -> bool:
        if self.user_id is None:
            return False

        await self.revoke_pat(self.user_id, self.pat_name)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()

        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't revoke the PAT for the following user:",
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
                "You are about to revoke the PATs of the following user:",
                "",
                f"- {self.user_id}",
                f"- name: `{self.pat_name}`",
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return f"""
**Usage**:
`!{self.KEYWORD} <email/user_id> <pat_name>`

**Purpose**:
Revoke the PATs of a specific user/email.

**Parameters**:
- `<email/user_id>`: user_id or email of the user.
- `<pat_name>`: exact name of the PAT. All active PATs with this name are revoked.
  `all` can be used to revoke all active PATs for the specified user.

**Examples**:
- `!{self.KEYWORD} user@domain 'Bot for MTE'`
- `!{self.KEYWORD} user@domain all`
"""
