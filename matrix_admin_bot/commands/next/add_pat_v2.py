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


def parse_add_pat_args(
    command_text: str,
) -> tuple[str, str, str, int | None] | None:
    """Parse `<email/user_id> [pat_name] [scope] [expires_in]`."""
    try:
        args = shlex.split(TYPOGRAPHIC_QUOTES.sub("'", command_text))
    except ValueError:
        logger.warning(
            "Cannot parse arguments - Check if quotes are closed: %s", command_text
        )
        return None
    if not 1 <= len(args) <= 4 or not all(arg.strip() for arg in args):
        logger.warning(
            "Cannot parse arguments - Expected 1 to 4 arguments: %s", command_text
        )
        return None

    expires_in = None
    if len(args) == 4:
        if not args[3].isdecimal() or int(args[3]) == 0:
            logger.warning(
                "Cannot parse arguments - expires_in must be a positive number: %s",
                command_text,
            )
            return None
        expires_in = int(args.pop())

    user, name, scope = args + [args[0] + "-pat", DEFAULT_SCOPE][len(args) - 1 :]
    return user, name, scope, expires_in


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
        self.expires_in: int | None = None
        self.failed_user_ids: list[str] = []

    async def add_pat(
        self, user_id: str, name: str, scope: str, expires_in: int | None
    ) -> bool:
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
            self.json_report,
            self.failed_user_ids,
            mas_user_id,
            user_id,
            name,
            scope,
            expires_in,
        )

    @override
    async def should_execute(self) -> bool:
        args = parse_add_pat_args(self.command_text)
        if args is None:
            return False

        user_id, self.name, self.scope, self.expires_in = args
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

        await self.add_pat(self.user_id, self.name, self.scope, self.expires_in)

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
                f"- expires in (seconds): `{self.expires_in or 'never'}`",
            ]
        )

    @property
    @override
    def help_message(self) -> str:
        return f"""
**Usage**:
`!{self.KEYWORD} <email/user_id> <pat_name> <scope> <expires_in>`

**Purpose**:
Add a PAT for a specific user/email.

**Parameters**:
- `<email/user_id>`: user_id or email of the user.
- `<pat_name>` (Optional): the name of the PAT. Has to be with single quote.
- `<scope>` (Optional but required <pat_name> to be set): the scope of the PAT.
  By default, the scope is set to `{DEFAULT_SCOPE}`. Has to be with single quote.
- `<expires_in>` (Optional but requires <pat_name> and <scope>): lifetime of the PAT
  in seconds. By default, the PAT never expires.

**Examples**:
- `!{self.KEYWORD} user@domain`
- `!{self.KEYWORD} user@domain 'Bot for MTE'`
- `!{self.KEYWORD} user@domain 'Test-e2e-CI' 'urn:mas:admin {DEFAULT_SCOPE} urn:synapse:admin:*'`
- `!{self.KEYWORD} user@domain 'Bot for MTE' '{DEFAULT_SCOPE}' 86400`
"""  # noqa: E501
