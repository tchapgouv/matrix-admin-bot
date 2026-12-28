import re
import shlex
from typing import TYPE_CHECKING, Any, override

import structlog

from matrix_admin_bot import UserRelatedCommand
from matrix_admin_bot.admin_client import AdminClient
from matrix_command_bot.util import get_server_name, is_local_user

if TYPE_CHECKING:
    from collections.abc import Mapping

    from matrix_bot.bot import MatrixClient
    from nio import MatrixRoom, RoomMessage

logger = structlog.getLogger(__name__)

DEFAULT_SCOPE = "urn:matrix:org.matrix.msc2967.client:api:*"
TYPOGRAPHIC_QUOTES = re.compile(r"(?<!\S)[‘“]|[’”](?!\S)")  # noqa: RUF001


def parse_add_pat_args(command_text: str) -> tuple[str, str, str] | None:
    """Parse `<email/user_id> [pat_name] [scope]`. Renvoie None si invalide."""
    try:
        args = shlex.split(TYPOGRAPHIC_QUOTES.sub("'", command_text))
    except ValueError:
        logger.warning(
            "Cannot parse arguments - Check if quotes are closed: %s", command_text
        )
        return None
    if not 1 <= len(args) <= 3 or not all(arg.strip() for arg in args):
        logger.warning(
            "Cannot parse arguments - More than 3 arguments: %s", command_text
        )
        return None

    user, name, scope = args + [args[0] + "-pat", DEFAULT_SCOPE][len(args) - 1 :]
    return user, name, scope


class AddPATCommandV2(UserRelatedCommand):
    KEYWORD = "add_pat"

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
        self.name: str
        self.scope: str
        self.failed_user_ids: list[str] = []

    async def add_pat(self, user_id: str, name: str, scope: str) -> bool:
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

        # Create a PAT for the user
        return await self.admin_client.create_pat(
            self.json_report, self.failed_user_ids, mas_user_id, user_id, name, scope
        )

    @override
    async def should_execute(self) -> bool:
        args = parse_add_pat_args(self.command_text)
        if args is None:
            return False

        user_id, self.name, self.scope = args
        # we try to transform email -> mxid
        if self.transform_cmd_input_fct:
            [user_id] = await self.transform_cmd_input_fct(self.__class__, [user_id])

        if not is_local_user(user_id, self.server_name):
            return False

        self.user_id = user_id
        return True

    @override
    async def simple_execute(self) -> bool:
        if self.user_id is None:
            return False

        await self.add_pat(self.user_id, self.name, self.scope)

        if self.json_report:
            self.json_report["command"] = self.KEYWORD
            await self.send_report()

        if self.failed_user_ids:
            text = "\n".join(
                [
                    "Couldn't create a PAT for the following user:",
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
                "You are about to create a PAT for the following user :",
                "",
                f"- {self.user_id}",
                f"- with name: `{self.name}`",
                f"- with scope: `{self.scope}`",
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return f"""
**Usage**:
`!{self.KEYWORD} <email/user_id> <pat_name> <scope>`

**Purpose**:
Add a PAT for a specific user/email.

**Parameters**:
- `<email/user_id>`: user_id or email of the user.
- `<pat_name>` (Optional): the name of the PAT. Has to be with single quote.
- `<scope>` (Optional but required <pat_name> to be set): the scope of the PAT.
  By default, the scope is set to `{DEFAULT_SCOPE}`. Has to be with single quote.

**Examples**:
- `!{self.KEYWORD} user@domain`
- `!{self.KEYWORD} user@domain 'Bot for MTE'`
- `!{self.KEYWORD} user@domain 'Test-e2e-CI' 'urn:mas:admin {DEFAULT_SCOPE} urn:synapse:admin:*'`
"""  # noqa: E501
