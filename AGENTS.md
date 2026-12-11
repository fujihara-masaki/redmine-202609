# Repository guidance

- This repository is public. Never add actual server names, credentials, internal issue data, or real API responses.
- API application code must remain read-only: only explicitly implemented `GET` endpoints are allowed. Do not add a generic request/path command.
- Automated tests must mock HTTP and must not require an API key.
- Keep standard Redmine behavior separate from assumptions that need verification on the target installation.
- Run `python -m pytest` before committing.

## Public repository information handling

Limit public content to general technical specifications and software designs, source code,
fictional configuration examples and test data, automated test results, appropriately
generalized real-environment findings cleared for publication, and general security
requirements and usage precautions. Confirm that source code and design material can be
published before including them.

Keep the following information out of the public repository and all related public material.

- Actual credentials, API keys, tokens, passwords, server names, connection endpoints, and
  internal network settings.
- Actual user IDs, login names, organization names, project IDs, issue IDs, business data,
  API responses, real-environment logs, and screenshots.
- Environment-specific configuration files and storage paths.
- Organization-specific security policies and interpretations, access control settings,
  credential storage and management practices, and verification, approval, or compliance status.
- Security issues and operational history specific to a real environment, business measurements
  or aggregates whose publication eligibility is unconfirmed, and any other non-public information.

Exclude details that could reveal non-public information about an organization when combined
with other public information, even if each detail appears harmless by itself.

Apply these rules to source code, documentation, configuration examples, test code and data,
Git commits and messages, branch names, PR and issue titles, bodies and comments, GitHub
Actions logs and artifacts, and any other development output that may become public.
An entry in `.gitignore` alone does not protect secrets.

Use publishable technical information and fictional data for development and testing. Do not
include information in external AI or tool inputs, requests, logs, or artifacts unless you
have confirmed that it may be published and shared externally. Do not request real-environment
details when work can proceed without them.

If publication eligibility is unclear, omit the information. Use a generalized technical
description only if it can be published safely. Anonymization alone does not authorize
publication. If work requires non-public information, limit the scope and ask the user for
an alternative that can be published.

## Verification and documentation

Keep detailed real-environment verification records outside this repository. In public
documentation, include only generalized technical findings after confirming they can be published.

Distinguish automated tests run by developers or AI, real-environment checks run by users,
unverified items, and formal approval for use. Successful real-environment checks alone do
not establish approval for use or compliance with security requirements. Record checks and
approvals as complete only when they have actually been performed or confirmed, respectively.
Keep general security requirements intact when removing environment-specific details.

## Publication checks

Before committing, pushing, opening a PR, or posting a public comment, review the information
the action could expose. Check new files, working-tree and staged diffs, the contents and
messages of every commit to be published, branch names, PR titles and bodies, public comments,
test data, logs, and artifacts. Review intermediate commits even when their contents are absent
from the final diff. If you find secrets or information whose publication eligibility is unclear,
correct the material before proceeding with publication.

If information already published may be unsuitable for release, stop publication and notify
the user without repeating the information in a PR, comment, or other public channel. Follow
the user's instructions for next steps. Closing a PR or deleting a branch does not establish
that previously published information has been fully removed.
