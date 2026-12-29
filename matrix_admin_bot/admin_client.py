import asyncio
import json
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import structlog
from aiohttp import ClientResponse
from multidict import CIMultiDict, CIMultiDictProxy

from matrix_command_bot.util import get_localpart_from_id

if TYPE_CHECKING:
    from matrix_bot.bot import MatrixClient

logger = structlog.getLogger(__name__)

VERIFY_SSL_CERT = True

MS_PER_DAY = 24 * 60 * 60 * 1000


class AdminClient:
    """
    Admin Client
    """

    def __init__(
        self,
        synapse_client: MatrixClient,
        mas_base_url: str,
        mas_access_token: str,
    ) -> None:
        self.base_url = mas_base_url.rstrip("/")
        self.access_token = mas_access_token

        self.synapse_client = synapse_client

    async def send_to_mas(
        self,
        method: str,
        endpoint: str,
        headers: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> ClientResponse:
        url = f"{self.base_url}" + endpoint
        if headers is None:
            headers = {}
        headers.update({"Authorization": f"Bearer {self.access_token}"})
        kwargs["headers"] = headers
        # At this point the client session should always be available
        # since the sync loop is already running.
        assert self.synapse_client.client_session  # noqa: S101
        return await self.synapse_client.client_session.request(method, url, **kwargs)

    async def send_to_synapse(
        self,
        method: str,
        endpoint: str,
        access_token: str | None = None,
        headers: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> ClientResponse:
        if headers is None:
            headers = {}
        headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "matrix-admin-bot",
                "Authorization": f"Bearer {access_token or self.access_token}",
            }
        )
        return await self.synapse_client.send(
            method, endpoint, headers=headers, **kwargs
        )

    async def send_to_mas_with_retry(
        self, method: str, endpoint: str, max_retry: int = 5
    ) -> ClientResponse:
        for retry_nb in range(max_retry):
            try:
                resp = await self.send_to_mas(method, endpoint=endpoint)
                if resp.ok:
                    return resp
            except Exception as e:
                logger.warning("Request to MAS has failed", exc_info=e)
                # use some backoff
                await asyncio.sleep(0.5 * retry_nb)

        class FakeClientResponse(ClientResponse):
            def __init__(self, status: int, reason: str) -> None:
                self.status = status
                self.reason = reason
                # Minimal state required by the ClientResponse helpers used by
                # decode_client_response (headers/text/json).
                self._headers = CIMultiDictProxy(
                    CIMultiDict({"Content-Type": "text/plain"})
                )
                self._cache: dict[str, Any] = {}
                self._body = b""

        return FakeClientResponse(500, "Internal Server Error")

    async def decode_client_response(self, resp: ClientResponse) -> Any:  # noqa: ANN401
        if resp.headers.get("Content-Type", "").startswith("application/json") is True:
            return await resp.json()
        return await resp.text()

    async def is_email_valid(
        self, server_name: str | None, email: str | None
    ) -> tuple[bool, str]:
        if email is None or email.startswith("@") or "@" not in email:
            return False, f"Email={email} is not valid: missing @"
        homeserver = await self.get_homeserver(email)
        result: bool = homeserver is not None and homeserver == server_name
        if not result:
            return False, f"Email={email} is not valid: Wrong homeserver-{homeserver}"
        return True, ""

    async def get_homeserver(self, email: str) -> str | None:
        resp = await self.send_to_synapse(
            "GET", f"/_matrix/identity/api/v1/info?medium=email&address={email}"
        )
        if resp.ok:
            json_body = await self.decode_client_response(resp)
            return json_body.get("hs", None)
        return None

    async def get_mas_user_id(
        self, json_report: dict[str, Any], failed_user_ids: list[str], user_id: str
    ) -> str | None:
        username = get_localpart_from_id(user_id)
        endpoint = f"/api/admin/v1/users/by-username/{username}"
        resp = await self.send_to_mas("GET", endpoint=endpoint)

        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot get user from localpart {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return None
        return json_body["data"]["id"]

    async def get_users(
        self, server_name: str | None, json_report: dict[str, Any], limit: int = 100
    ) -> set[str]:
        if server_name is None:
            return set()

        users: set[str] = set()
        endpoint = f"/api/admin/v1/users?filter[status]=active&page[first]={limit}"
        resp = await self.send_to_mas_with_retry("GET", endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = "Cannot get all users from MAS"
            json_report["details"]["get_users"] = {
                "error": error,
                "description": json_body,
            }
            logger.warning(
                "%s - %s users has been retrieved: %s",
                error,
                len(users),
                f"{resp.status}-{resp.reason}-{json_body}",
            )
            return users

        nb_users = 0
        if json_body.get("meta") and json_body.get("meta").get("count"):
            nb_users = json_body["meta"]["count"]

        while True:
            users = users | {
                f"@{user['attributes']['username']}:{server_name}"
                for user in json_body["data"]
                if user["type"] == "user"
            }
            # Update user count
            if json_body.get("meta") and json_body.get("meta").get("count"):
                nb_users = json_body["meta"]["count"]
            if json_body.get("links") and json_body.get("links").get("next"):
                endpoint = json_body["links"]["next"]
                resp = await self.send_to_mas_with_retry("GET", endpoint)
                json_body = await self.decode_client_response(resp)
                if not resp.ok:
                    error = "Cannot get all users from MAS"
                    json_report["details"]["get_users"] = {
                        "error": error,
                        "description": json_body,
                    }
                    logger.warning(
                        "%s - %s users has been retrieved: %s",
                        error,
                        len(users),
                        f"{resp.status}-{resp.reason}-{json_body}",
                    )
                    return set()
            else:
                break

        # Check if we have retrieve all users
        if nb_users > len(users):
            logger.warning(
                "Not all users have been retrieved : %s/%s users", len(users), nb_users
            )
            error = "Cannot get all users from MAS"
            json_report["details"]["get_users"] = {
                "error": error,
                "description": f"Not all users have been retrieved : "
                f"{len(users)}/{nb_users} users",
            }
            return set()

        return users

    async def get_devices_from_synapse(
        self, json_report: dict[str, Any], user_id: str
    ) -> None:
        endpoint = f"/_synapse/admin/v2/users/{user_id}/devices"
        resp = await self.send_to_synapse(
            "GET",
            endpoint=endpoint,
        )
        if resp.ok:
            json_body = await resp.json()
            json_report[user_id]["devices"] = json_body.get("devices", [])
            logger.info("Devices : %s", json_report[user_id]["devices"])

    async def get_user_from_synapse(
        self, json_report: dict[str, Any], failed_user_ids: list[str], user_id: str
    ) -> bool:
        endpoint = f"/_synapse/admin/v2/users/{user_id}"
        resp = await self.send_to_synapse(
            "GET",
            endpoint=endpoint,
        )
        if resp.ok:
            json_body = await resp.json()
            json_report[user_id]["user"] = json_body
            json_report[user_id]["user"]["creation_ts_formatted"] = format_timestamp(
                json_report[user_id]["user"]["creation_ts"]
            )
            json_report[user_id]["user"]["last_seen_ts_formatted"] = format_timestamp(
                json_report[user_id]["user"]["last_seen_ts"]
            )
            return True
        json_body = await resp.json()
        error = f"Cannot get user information from localpart {user_id}"
        json_report[user_id]["errors"].append(
            {"error": error, "description": json_body}
        )
        failed_user_ids.append(user_id)
        return False

    async def update_user_from_synapse(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        user_id: str,
        data: str,
    ) -> bool:
        endpoint = f"/_synapse/admin/v2/users/{user_id}"
        resp = await self.send_to_synapse(
            "PUT",
            endpoint=endpoint,
            data=data,
        )
        if resp.ok:
            return True
        json_body = await resp.json()
        error = f"Cannot update user information from localpart {user_id}"
        json_report[user_id]["errors"].append(
            {"error": error, "description": json_body}
        )
        failed_user_ids.append(user_id)
        return False

    async def get_all_sessions(
        self,
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        all_sessions: list[dict[str, Any]] = []
        for session_type in ["compat", "oauth2", "user", "personal"]:
            sessions = await self.get_sessions(session_type, mas_user_id, user_id)
            all_sessions.extend(sessions)
        return all_sessions

    async def update_account_validity(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        user_id: str,
        expiration_ts: int,
    ) -> bool:
        endpoint = "/_synapse/tchap/admin/email_account_validity/update"
        resp = await self.send_to_synapse(
            "POST",
            endpoint=endpoint,
            data=json.dumps(
                {
                    "user_id": user_id,
                    "expiration_ts": expiration_ts,
                    "enable_renewal_emails": "true",
                }
            ),
        )
        if not resp.ok:
            error = f"Cannot update user information from localpart {user_id}"
            logger.info("Account Validity failed for %s: %s", user_id, error)
            json_body = await resp.json()
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_body = await resp.json()
        logger.info("Account Validity Done for %s: %s", user_id, str(json_body))
        json_report[user_id]["expiration_ts"] = json_body["expiration_ts"]
        json_report[user_id]["expiration_ts_formatted"] = format_timestamp(
            json_report[user_id]["expiration_ts"]
        )
        return True

    async def get_sessions(
        self,
        session_type: str,
        mas_user_id: str | None = None,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "filter[status]": "active",
            "page[first]": 100000,
        }
        if mas_user_id is not None:
            user_filter_key = "actor_user" if session_type == "personal" else "user"
            params[f"filter[{user_filter_key}]"] = mas_user_id
        endpoint = f"/api/admin/v1/{session_type}-sessions"
        resp = await self.send_to_mas("GET", endpoint=endpoint, params=params)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            raise RuntimeError(
                f"Cannot get {session_type} sessions for "
                f"{'all' if user_id is None else user_id}"
            )
        sessions = json_body.get("data", [])

        if session_type == "oauth2":
            for session in sessions:
                scope_list = session.get("attributes", {}).get("scope")
                scopes: list[str] = scope_list.split() if scope_list else []
                device_id = None
                for scope in scopes:
                    for scope_prefix in [
                        "urn:matrix:client:device:",
                        "urn:matrix:org.matrix.msc2967.client:device:",
                    ]:
                        if scope.startswith(scope_prefix):
                            device_id = scope[len(scope_prefix) :]
                            break
                if device_id:
                    session["attributes"]["device_id"] = device_id

        return sessions

    async def get_compat_sessions(
        self,
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        return await self.get_sessions("compat", mas_user_id, user_id)

    async def get_user_sessions(
        self,
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        return await self.get_sessions("user", mas_user_id, user_id)

    async def get_oauth2_sessions(
        self,
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        return await self.get_sessions("oauth2", mas_user_id, user_id)

    async def get_personal_sessions(
        self,
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        return await self.get_sessions("personal", mas_user_id, user_id)

    async def get_all_personal_sessions(self) -> list[dict[str, Any]]:
        return await self.get_sessions("personal")

    async def set_password(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        password: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/set-password"
        data = {"password": password, "skip_password_check": True}
        resp = await self.send_to_mas("POST", endpoint=endpoint, json=data)
        if not resp.ok:
            json_body = await self.decode_client_response(resp)
            error = f"Cannot reset password for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        return True

    async def kill_all_sessions(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/kill-sessions"
        resp = await self.send_to_mas("POST", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot kill all sessions {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        return True

    async def lock(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/lock"
        resp = await self.send_to_mas("POST", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot lock for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def unlock(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/unlock"
        resp = await self.send_to_mas("POST", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot unlock for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def deactivate(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/deactivate"
        data = {"skip_erase": True}
        resp = await self.send_to_mas("POST", endpoint=endpoint, json=data)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot deactivate for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def reactivate(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/users/{mas_user_id}/reactivate"
        resp = await self.send_to_mas("POST", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot reactivate for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def find_emails(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        user_id: str,
        params: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        endpoint = "/api/admin/v1/user-emails"
        resp = await self.send_to_mas("GET", endpoint=endpoint, params=params)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            if resp.status == 404:
                return []
            error = f"Cannot find emails with {params} for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return None
        json_report[user_id]["description"] = json_body["data"]
        return json_body["data"]

    async def remove_email(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        user_email_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/user-emails/{user_email_id}"
        resp = await self.send_to_mas("DELETE", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot remove email {user_email_id} for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        return True

    async def add_email(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
        email: str,
    ) -> bool:
        endpoint = "/api/admin/v1/user-emails"
        data = {"user_id": mas_user_id, "email": email}
        resp = await self.send_to_mas("POST", endpoint=endpoint, json=data)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot add email {email} for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def find_upstream_oauth_links(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
    ) -> list[dict[str, Any]] | None:
        params = {
            "filter[user]": mas_user_id,
            "page[first]": 100,
        }
        endpoint = "/api/admin/v1/upstream-oauth-links"
        resp = await self.send_to_mas("GET", endpoint=endpoint, params=params)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            if resp.status == 404:
                return []
            error = f"Cannot find upstream OAuth links for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return None
        return json_body.get("data", [])

    async def find_last_upstream_id_token_claims(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        link: dict[str, Any],
        user_id: str,
    ) -> dict[str, Any] | None:
        """Find the claims of the last ID token of the link's OAuth sessions."""
        params = {
            "filter[provider]": link["attributes"]["provider_id"],
            "filter[sub-claim]": link["attributes"]["subject"],
            "page[last]": 100,
        }
        endpoint = "/api/admin/v1/upstream-oauth-sessions"
        resp = await self.send_to_mas("GET", endpoint=endpoint, params=params)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            if resp.status == 404:
                return None
            error = f"Cannot find upstream OAuth sessions for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return None
        # The sessions are ordered by their ULID, which encodes the creation
        # time: the last ID token is the one of the most recent session with
        # ID token claims.
        last_claims: dict[str, Any] | None = None
        last_session_id = ""
        for session in json_body.get("data", []):
            claims = session.get("attributes", {}).get("id_token_claims")
            if claims is not None and session.get("id", "") > last_session_id:
                last_session_id = session["id"]
                last_claims = claims
        return last_claims

    async def remove_upstream_oauth_link(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        link_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/upstream-oauth-links/{link_id}"
        resp = await self.send_to_mas("DELETE", endpoint=endpoint)
        if not resp.ok:
            json_body = await self.decode_client_response(resp)
            error = f"Cannot remove upstream OAuth link {link_id} for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        return True

    async def get_latest_policy_data(self) -> dict[str, Any] | None:
        """Get the latest policy data from MAS.

        Returns None when no policy data has ever been set.
        """
        endpoint = "/api/admin/v1/policy-data/latest"
        resp = await self.send_to_mas("GET", endpoint=endpoint)
        if resp.status == 404:
            return None
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = "Cannot get the latest policy data from MAS"
            logger.warning(
                error,
                status=resp.status,
                reason=resp.reason,
                body=json_body,
            )
            raise RuntimeError(error)
        return json_body["data"]["attributes"]["data"]

    async def set_policy_data(self, data: dict[str, Any]) -> bool:
        """Set the policy data on MAS.

        This replaces the whole policy data: read the current data first
        with `get_latest_policy_data` to preserve the other keys.
        """
        endpoint = "/api/admin/v1/policy-data"
        resp = await self.send_to_mas("POST", endpoint=endpoint, json={"data": data})
        if not resp.ok:
            json_body = await self.decode_client_response(resp)
            logger.warning(
                "Cannot set the policy data on MAS",
                status=resp.status,
                reason=resp.reason,
                body=json_body,
            )
            return False
        return True

    async def get_expiration_date(
        self, json_report: dict[str, Any], user_id: str
    ) -> bool:
        endpoint = "/_synapse/tchap/admin/email_account_validity/get"
        resp = await self.send_to_synapse(
            "POST",
            endpoint=endpoint,
            data=json.dumps({"user_id": user_id}),
        )
        if resp.ok:
            json_body = await resp.json()
            json_report[user_id]["expiration"] = json_body
            json_report[user_id]["expiration"]["expiration_ts_formatted"] = (
                format_timestamp(json_report[user_id]["expiration"]["expiration_ts"])
            )
            for index, email_period in enumerate(
                json_report[user_id]["expiration"]["email_sent"]
            ):
                period = str(ms_to_days(email_period[0])) + " days"
                json_report[user_id]["expiration"]["email_sent"][index].append(period)
            return True
        error = f"Cannot get user expiration from localpart {user_id}"
        json_report[user_id]["expiration"] = error
        return False

    async def delete_expiration_date(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        user_id: str,
    ) -> bool:
        endpoint = "/_synapse/tchap/admin/email_account_validity/delete"
        resp = await self.send_to_synapse(
            "POST",
            endpoint=endpoint,
            data=json.dumps({"user_id": user_id}),
        )
        if resp.ok:
            return True
        json_body = await resp.json()
        error = f"Cannot remove user expiration from localpart {user_id}"
        json_report[user_id]["errors"].append(
            {"error": error, "description": json_body}
        )
        failed_user_ids.append(user_id)
        return False

    async def get_red_list_status(
        self, json_report: dict[str, Any], user_id: str
    ) -> bool:
        endpoint = f"/_synapse/tchap/admin/tchap_red_list/{user_id}"
        resp = await self.send_to_synapse("GET", endpoint=endpoint)
        if resp.ok:
            json_body = await resp.json()
            json_report[user_id]["red_list"] = json_body
            return True
        error = f"Cannot get user red list status from localpart {user_id}"
        json_report[user_id]["red_list"] = error
        return False

    async def remove_red_list_status(
        self, json_report: dict[str, Any], user_id: str
    ) -> bool:
        endpoint = f"/_synapse/tchap/admin/tchap_red_list/{user_id}"
        resp = await self.send_to_synapse(
            "POST", endpoint=endpoint, data=json.dumps({"hide_profile": False})
        )
        if resp.ok:
            json_body = await resp.json()
            json_report[user_id]["red_list"] = json_body
            return True
        error = f"Cannot remove user red list status from localpart {user_id}"
        json_report[user_id]["red_list"] = error
        return False

    async def create_pat(  # noqa: PLR0917
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        mas_user_id: str,
        user_id: str,
        name: str,
        scope: str,
        expires_in: int | None = None,
    ) -> bool:
        endpoint = "/api/admin/v1/personal-sessions"
        data: dict[str, Any] = {
            "actor_user_id": mas_user_id,
            "human_name": name,
            "scope": scope,
        }
        if expires_in is not None:
            data["expires_in"] = expires_in
        resp = await self.send_to_mas("POST", endpoint=endpoint, json=data)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot create PAT for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id]["description"] = json_body["data"]
        return True

    async def revoke_pat(
        self,
        json_report: dict[str, Any],
        failed_user_ids: list[str],
        personal_session_id: str,
        user_id: str,
    ) -> bool:
        endpoint = f"/api/admin/v1/personal-sessions/{personal_session_id}/revoke"
        resp = await self.send_to_mas("POST", endpoint=endpoint)
        json_body = await self.decode_client_response(resp)
        if not resp.ok:
            error = f"Cannot revoke PAT {personal_session_id} for {user_id}"
            json_report[user_id]["errors"].append(
                {"error": error, "description": json_body}
            )
            failed_user_ids.append(user_id)
            return False
        json_report[user_id][personal_session_id] = json_body["data"]
        return True


def format_timestamp(ts: int | None) -> str | None:
    if ts is None:
        return None
    # if ts is in ms (> 1e10), we convert to second
    if ts > 1e10:
        ts = int(ts / 1000)
    return datetime.fromtimestamp(ts, tz=ZoneInfo("Europe/Paris")).strftime(
        "%d/%m/%Y %H:%M:%S",
    )


def ms_to_days(ms: int) -> float:
    return ms / MS_PER_DAY
