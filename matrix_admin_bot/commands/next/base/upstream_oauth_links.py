import json
from typing import Any

from matrix_admin_bot.admin_client import AdminClient


async def find_and_remove_upstream_oauth_links(
    admin_client: AdminClient,
    json_report: dict[str, Any],
    failed_user_ids: list[str],
    mas_user_id: str,
    user_id: str,
) -> tuple[list[dict[str, Any]], int] | None:
    """Find all upstream OAuth links of a user and remove them.

    Returns the found links and the number of removed links, or None if the
    links could not be listed.
    """
    links = await admin_client.find_upstream_oauth_links(
        json_report, failed_user_ids, mas_user_id, user_id
    )
    if links is None:
        return None

    removed_links = 0
    for link in links:
        result = await admin_client.remove_upstream_oauth_link(
            json_report, failed_user_ids, link["id"], user_id
        )
        if result:
            removed_links += 1

    return links, removed_links


async def remove_external_ids_matching_links(
    admin_client: AdminClient,
    json_report: dict[str, Any],
    failed_user_ids: list[str],
    links: list[dict[str, Any]],
    user_id: str,
) -> None:
    """Remove from Synapse the external ids matching the subjects of the
    given upstream OAuth links."""
    user_exists = await admin_client.get_user_from_synapse(
        json_report, failed_user_ids, user_id
    )
    if not user_exists:
        return

    mas_subjects = {link["attributes"]["subject"] for link in links}

    external_ids = [
        external_id
        for external_id in json_report[user_id]["user"]["external_ids"]
        if external_id["external_id"] not in mas_subjects
    ]
    # Only update if there is any removal to perform
    if len(json_report[user_id]["user"]["external_ids"]) != len(external_ids):
        data = json.dumps({"external_ids": external_ids})
        await admin_client.update_user_from_synapse(
            json_report, failed_user_ids, user_id, data
        )
        json_report[user_id]["user"]["external_ids"] = external_ids
