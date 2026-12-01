from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .client import RedmineClient
from .errors import AppError


def issue_conditions(
    project_id: str,
    status_id: str = "*",
    include_subprojects: bool = False,
    tracker_id: int | None = None,
) -> dict[str, Any]:
    conditions: dict[str, Any] = {
        "project_id": project_id,
        "status_id": status_id,
        # Omitting this can defer to Redmine's display_subprojects_issues setting.
        "subproject_id": "*" if include_subprojects else "!*",
        "sort": "id:asc",
    }
    if tracker_id is not None:
        conditions["tracker_id"] = tracker_id
    return conditions


def iter_issue_pages(
    client: RedmineClient, conditions: dict[str, Any], *, for_detection: bool = False
) -> Iterator[list[dict[str, Any]]]:
    """Yield pages under the shared offset, count and uniqueness checks."""
    seen: set[int] = set()
    offset = 0
    expected_total: int | None = None
    action = "detection" if for_detection else "export"
    for _ in range(client.config.max_pages):
        params = {**conditions, "limit": client.config.page_size, "offset": offset}
        payload = client.issue_page(params)
        page = payload.get("issues")
        total = payload.get("total_count")
        returned_offset = payload.get("offset")
        if (
            not isinstance(page, list)
            or not isinstance(total, int)
            or not isinstance(returned_offset, int)
            or (
                for_detection
                and (type(total) is not int or type(returned_offset) is not int)
            )
        ):
            raise AppError("issue response has an unexpected pagination structure")
        if returned_offset != offset:
            raise AppError("server returned a non-progressing or unexpected offset")
        if expected_total is None:
            expected_total = total
            if total > client.config.max_issues:
                raise AppError("issue count exceeds configured maximum")
        elif total != expected_total:
            message = (
                "issue count changed during retrieval; state was not updated"
                if for_detection
                else "issue count changed during retrieval; export was not written"
            )
            raise AppError(message)
        if not page and len(seen) < total:
            raise AppError("server returned an empty page before retrieval completed")
        for issue in page:
            issue_id = issue.get("id") if isinstance(issue, dict) else None
            if not isinstance(issue_id, int):
                raise AppError("issue response contains an invalid issue ID")
            if issue_id in seen:
                message = (
                    "duplicate issue ID detected; state was not updated"
                    if for_detection
                    else "duplicate issue ID detected; export was not written"
                )
                raise AppError(message)
            seen.add(issue_id)
            if len(seen) > client.config.max_issues:
                raise AppError(f"maximum issue count reached before {action} completed")
        if len(seen) > total:
            raise AppError("server returned more issues than total_count")
        yield page
        complete = len(seen) == total
        offset += len(page)
        if page:
            del issue
        del page, payload
        if complete:
            return
    raise AppError(f"maximum page count reached before {action} completed")
