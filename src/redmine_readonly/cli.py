from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from .client import RedmineClient
from .config import load_config
from .detection import DEFAULT_HOLD_THRESHOLD, detect, positive_number
from .errors import AppError
from .exporter import fetch_issues
from .fields import FIELD_PROFILES
from .followup import prepare_followup
from .output import write_outputs


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="redmine-readonly")
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="TOML configuration path (must not contain API key)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate settings and authentication")
    resolve = commands.add_parser(
        "resolve-project", help="resolve a project identifier to its numeric ID"
    )
    resolve.add_argument(
        "--project", required=True, help="project numeric ID or identifier"
    )
    export = commands.add_parser("export", help="export issues as CSV and JSON")
    export.add_argument(
        "--project",
        required=True,
        help=(
            "project ID; use the verified numeric ID for QUICK2 "
            "(resolve identifiers with resolve-project)"
        ),
    )
    export.add_argument(
        "--fields",
        choices=FIELD_PROFILES,
        default="basic",
        help="local output field profile (default: basic)",
    )
    export.add_argument(
        "--status",
        default="*",
        help="explicit Redmine status filter (default: * for all statuses)",
    )
    export.add_argument("--tracker", type=int, help="optional tracker ID")
    export.add_argument("--include-subprojects", action="store_true")
    export.add_argument(
        "--include-jst-columns",
        action="store_true",
        help="add JST display columns while retaining raw API timestamps",
    )
    export.add_argument("--output-dir", type=Path, required=True)
    export.add_argument(
        "--followup-config", type=Path, help="enable local follow-up using rule TOML"
    )
    export.add_argument(
        "--as-of", help="follow-up calendar date YYYY-MM-DD (default: today in JST)"
    )
    detection = commands.add_parser(
        "detect", help="track first-seen issue IDs in SQLite"
    )
    actions = detection.add_subparsers(dest="detection_action", required=True)
    for action, help_text in (
        ("init", "create an initial baseline in a new state DB"),
        ("scan", "find first-seen IDs using an existing state DB"),
        ("status", "show the state and candidates for the authenticated scope"),
    ):
        operation = actions.add_parser(action, help=help_text)
        operation.add_argument(
            "--project", required=True, type=positive_number, help="numeric project ID"
        )
        operation.add_argument("--state-db", required=True, type=Path)
        operation.add_argument(
            "--include-subprojects",
            action="store_true",
            help="include verified descendant projects (default: project only)",
        )
        if action == "scan":
            operation.add_argument(
                "--hold-threshold",
                type=positive_number,
                default=DEFAULT_HOLD_THRESHOLD,
                help=f"hold all new IDs above this count (default: {DEFAULT_HOLD_THRESHOLD})",
            )
    return parser


def _api_key() -> str:
    key = os.environ.get("REDMINE_API_KEY")
    if key is None and sys.stdin.isatty():
        key = getpass.getpass("Redmine API key: ")
    if not key:
        raise AppError("set REDMINE_API_KEY or run interactively to enter the API key")
    return key


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        rules, as_of = (None, None)
        if args.command == "export":
            rules, as_of = prepare_followup(
                args.followup_config, args.as_of, args.status
            )
        client = RedmineClient(load_config(args.config), _api_key())
        if args.command == "check":
            user = client.current_user()
            login = user.get("login")
            suffix = f", login={login}" if isinstance(login, str) else ""
            print(f"OK: authenticated (user_id={user['id']}{suffix})")
        elif args.command == "resolve-project":
            project = client.project(args.project)
            print(f"numeric_project_id: {project['id']}")
            print(f"identifier: {project['identifier']}")
            print(f"name: {project['name']}")
        elif args.command == "detect":
            result = detect(
                client,
                args.detection_action,
                args.project,
                args.state_db,
                getattr(args, "hold_threshold", DEFAULT_HOLD_THRESHOLD),
                include_subprojects=args.include_subprojects,
            )
            print(f"OK: detect {args.detection_action}")
            print(f"State DB: {args.state_db}")
            print(f"Project ID: {args.project}")
            if args.include_subprojects:
                print(
                    f"Include subprojects: yes ({result.project_count} verified projects)"
                )
            else:
                print("Include subprojects: no")
            print(f"Baseline (UTC): {result.baseline.completed_at}")
            print(f"Last successful retrieval (UTC): {result.latest.completed_at}")
            print(f"Issues in last retrieval: {result.latest.issue_count}")
            print(f"Observed issue IDs: {result.latest.observed_count}")
            print(f"New candidates: {len(result.new_ids)}")
            if result.new_ids:
                print("New candidate IDs: " + ", ".join(map(str, result.new_ids)))
            if args.detection_action == "scan":
                print(
                    f"Carried-over candidates: {len(result.candidates) - len(result.new_ids)}"
                )
            pending = sum(
                candidate.state == "pending" for candidate in result.candidates
            )
            print(f"Pending: {pending}")
            print(f"Held: {len(result.candidates) - pending}")
            if args.detection_action == "status":
                for candidate in result.candidates:
                    reason = (
                        f", reason={candidate.hold_reason}"
                        if candidate.hold_reason
                        else ""
                    )
                    print(
                        f"{candidate.issue_id}: {candidate.state}{reason}, "
                        f"visible={'yes' if candidate.visible else 'no'}, "
                        f"first_seen={candidate.first_seen_at}"
                    )
        else:
            result = fetch_issues(
                client,
                args.project,
                tracker_id=args.tracker,
                include_subprojects=args.include_subprojects,
                status_id=args.status,
                include_jst_columns=args.include_jst_columns,
                field_profile=args.fields,
                followup_rules=rules,
                as_of=as_of,
            )
            csv_path, json_path = write_outputs(result, args.output_dir)
            print(f"OK: exported {len(result.issues)} issues")
            if rules is not None:
                counts = result.metadata["followup"]["counts"]
                print(
                    f"Follow-up: target={counts['target']}, not_target={counts['not_target']}, indeterminate={counts['indeterminate']}"
                )
            print(f"CSV: {csv_path}")
            print(f"JSON: {json_path}")
        return 0
    except AppError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
