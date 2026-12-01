from __future__ import annotations

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from .client import RedmineClient
from .detection_scope import ProjectTree, fetch_project_tree, issue_project_id, valid_id
from .detection_state import (
    MAX_SQLITE_ID,
    Candidate,
    Run,
    create_baseline,
    issue_sets,
    list_candidates,
    load_state,
    open_state,
    save_scan,
)
from .errors import AppError
from .issue_pages import issue_conditions, iter_issue_pages

DEFAULT_HOLD_THRESHOLD = 20


@dataclass(frozen=True)
class DetectionResult:
    baseline: Run
    latest: Run
    new_ids: list[int]
    candidates: list[Candidate]
    project_count: int


def positive_number(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > MAX_SQLITE_ID:
        raise argparse.ArgumentTypeError(
            "expected a positive decimal integer (up to 2^63-1)"
        )
    return int(value)


def _current_scope(
    client: RedmineClient, project_id: int, saved_user: int | None
) -> int:
    user_id = client.current_user()["id"]
    if not valid_id(user_id):
        raise AppError("current-user response contains an invalid user ID")
    if saved_user is not None and saved_user != user_id:
        raise AppError("state DB does not match the authenticated Redmine user")
    if client.project(str(project_id))["id"] != project_id:
        raise AppError("project response does not match the requested project ID")
    return user_id


def _creation_time(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo is not None:
            return parsed
    return None


def _fetch_observations(
    client: RedmineClient, project_id: int, tree: ProjectTree | None
) -> dict[int, datetime | None]:
    observations: dict[int, datetime | None] = {}
    counts: Counter[int] = Counter()
    allowed_ids = tree.ids if tree is not None else frozenset({project_id})
    last_id = 0
    conditions = issue_conditions(str(project_id), include_subprojects=tree is not None)
    for page in iter_issue_pages(client, conditions, for_detection=True):
        for issue in page:
            issue_id = issue["id"]
            if not valid_id(issue_id) or issue_id <= last_id:
                raise AppError("issue IDs must be positive and strictly ascending")
            owner_id = issue_project_id(issue)
            if owner_id not in allowed_ids:
                raise AppError("issue has a missing or out-of-scope project ID")
            counts[owner_id] += 1
            observations[issue_id] = _creation_time(issue.get("created_on"))
            last_id = issue_id
        if page:
            del issue
        del page
    if tree is not None:
        _verify_issue_counts(client, counts, tree.ids)
        if fetch_project_tree(client, project_id) != tree:
            raise AppError(
                "visible project scope changed during retrieval; state was not updated"
            )
    return observations


def _verify_issue_counts(
    client: RedmineClient, counts: Counter[int], project_ids: frozenset[int]
) -> None:
    # Confirm the wildcard did not silently omit tickets from any verified project.
    for project_id in sorted(project_ids):
        conditions = issue_conditions(str(project_id))
        payload = client.issue_page({**conditions, "offset": 0, "limit": 1})
        total = payload.get("total_count")
        offset = payload.get("offset")
        sample = payload.get("issues")
        if (
            type(total) is not int
            or total != counts[project_id]
            or type(offset) is not int
            or offset != 0
            or not isinstance(sample, list)
            or len(sample) != min(total, 1)
        ):
            raise AppError(
                "per-project issue count could not be verified; state was not updated"
            )
        if sample and (
            not isinstance(sample[0], dict) or issue_project_id(sample[0]) != project_id
        ):
            raise AppError("per-project issue count returned an out-of-scope issue")


def _hold_reason(
    created_at: datetime | None,
    last_success: datetime,
    visibility_changed: bool,
    bulk: bool,
) -> str | None:
    if visibility_changed:
        return "visibility_changed"
    if bulk:
        return "bulk_detection"
    if created_at is None:
        return "creation_time_unknown"
    if created_at < last_success:
        return "created_before_last_success"
    return None


def _completed_at() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def detect(
    client: RedmineClient,
    command: str,
    project_id: int,
    state_db: Path,
    hold_threshold: int = DEFAULT_HOLD_THRESHOLD,
    *,
    include_subprojects: bool = False,
) -> DetectionResult:
    endpoint_hash = sha256(client.config.base_url.rstrip("/").encode()).hexdigest()
    initialize = command == "init"
    with open_state(state_db, initialize=initialize) as db:
        saved_user, saved_tree = None, None
        if not initialize:
            saved_user, saved_tree, baseline, latest = load_state(
                db, endpoint_hash, project_id, include_subprojects
            )
        user_id = _current_scope(client, project_id, saved_user)
        tree = fetch_project_tree(client, project_id) if include_subprojects else None
        project_count = len(tree.ids) if tree is not None else 1
        tree_hash = tree.fingerprint if tree is not None else None
        if not initialize and tree_hash != saved_tree:
            raise AppError(
                "visible project scope changed since init; state was not updated "
                "(see PR-3a operations)"
            )
        if command == "status":
            return DetectionResult(
                baseline, latest, [], list_candidates(db, latest.id), project_count
            )

        observations = _fetch_observations(client, project_id, tree)
        if initialize:
            baseline = create_baseline(
                db,
                endpoint_hash,
                project_id,
                user_id,
                _completed_at(),
                set(observations),
                tree_hash,
            )
            return DetectionResult(baseline, baseline, [], [], project_count)

        previous, observed = issue_sets(db, latest.id)
        completed_at = _completed_at()
        current = set(observations)
        missing = previous - current
        if len(missing) >= 3 and 2 * len(missing) >= len(previous):
            raise AppError(
                "large visibility drop; state was not updated (see PR-3a operations)"
            )

        new_ids = sorted(current - previous - observed)
        last_success = datetime.fromisoformat(latest.completed_at)
        new_candidates = {
            issue_id: _hold_reason(
                observations[issue_id],
                last_success,
                bool(missing),
                len(new_ids) > hold_threshold,
            )
            for issue_id in new_ids
        }
        latest = Run(
            latest.id + 1, completed_at, len(current), len(observed) + len(new_ids)
        )
        save_scan(db, latest, current, new_candidates, missing)
        return DetectionResult(
            baseline, latest, new_ids, list_candidates(db, latest.id), project_count
        )
