from __future__ import annotations

import json
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256

from .client import RedmineClient
from .detection_state import MAX_SQLITE_ID
from .errors import AppError


def valid_id(value: object) -> bool:
    return type(value) is int and 0 < value <= MAX_SQLITE_ID


def issue_project_id(issue: dict) -> int:
    project = issue.get("project")
    if not isinstance(project, dict) or not valid_id(project.get("id")):
        raise AppError("issue has a missing or out-of-scope project ID")
    return project["id"]


@dataclass(frozen=True)
class ProjectTree:
    ids: frozenset[int]
    fingerprint: str


def fetch_project_tree(client: RedmineClient, root_id: int) -> ProjectTree:
    projects = _fetch_projects(client)
    if root_id not in projects:
        raise AppError("requested project is missing from the visible project list")
    parents = {}
    for project_id, (parent, *_) in projects.items():
        if parent is not None and parent not in projects:
            raise AppError("project list contains an unverified parent relationship")
        parents[project_id] = () if parent is None else (parent,)

    subtree: set[int] = set()
    try:
        for project_id in TopologicalSorter(parents).static_order():
            if project_id == root_id or projects[project_id][0] in subtree:
                subtree.add(project_id)
    except CycleError:
        raise AppError(
            "project list contains a cycle in its parent relationships"
        ) from None
    # Keep the root's parent and the available visibility metadata in the hash.
    fingerprint = sha256(
        json.dumps([(key, projects[key]) for key in sorted(subtree)]).encode("ascii")
    ).hexdigest()
    return ProjectTree(frozenset(subtree), fingerprint)


def _fetch_projects(
    client: RedmineClient,
) -> dict[int, tuple[int | None, int | None, bool | None, bool | None]]:
    projects = {}
    total = None
    limit = client.config.page_size
    for _ in range(client.config.max_pages):
        offset = len(projects)
        payload = client.project_page({"limit": limit, "offset": offset})
        page = payload.get("projects")
        count = payload.get("total_count")
        returned_offset = payload.get("offset")
        if (
            not isinstance(page, list)
            or type(count) is not int
            or count < 0
            or type(returned_offset) is not int
            or returned_offset != offset
            or len(page) > limit
            or offset + len(page) > count
            or (not page and offset < count)
        ):
            raise AppError("project list has inconsistent pagination")
        if total is not None and count != total:
            raise AppError("project list count changed during retrieval")
        total = count
        if total > limit * client.config.max_pages:
            raise AppError("project list exceeds configured pagination limits")
        for project in page:
            if not isinstance(project, dict) or not valid_id(project.get("id")):
                raise AppError("project list contains an invalid project ID")
            project_id = project["id"]
            if project_id in projects:
                raise AppError("project list contains a duplicate project ID")
            parent_id = None
            if "parent" in project:
                parent = project["parent"]
                if not isinstance(parent, dict) or not valid_id(parent.get("id")):
                    raise AppError("project list contains an invalid parent ID")
                parent_id = parent["id"]
            for key, kind in (
                ("status", int),
                ("is_public", bool),
                ("inherit_members", bool),
            ):
                if key in project and type(project[key]) is not kind:
                    raise AppError("project list contains invalid visibility metadata")
            projects[project_id] = (
                parent_id,
                project.get("status"),
                project.get("is_public"),
                project.get("inherit_members"),
            )
        if len(projects) == total:
            return projects
    raise AppError("maximum page count reached before project list completed")
