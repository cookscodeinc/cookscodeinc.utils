# Agent sandbox host utility role

Provision a dedicated, locked local agent identity on Debian-family hosts,
without using the administrator account role. Existing matching account IDs
and home contents are preserved. Supplemental groups are removed, the
host login shell is disabled, and the private home is set to mode 0700.
Explicitly named existing protected directories receive a nonrecursive deny
ACL without recalculating existing ACL masks. Verify effective sudo denial
and access denial before deploying the agent.

## Role Variables

| Variable | Default | Description |
| --- | --- | --- |
| `agent_sandbox_name` | `"agent"` | Dedicated account and matching private group name. |
| `agent_sandbox_name_pattern` | `"^(agent\|ai-agent-[a-z0-9][a-z0-9-]{0,19})$"` | The account name must match this regular expression, so the role is never pointed at a person's or an admin's account. A site whose agent account has another name sets both. |
| `agent_sandbox_uid` | `0` | Allocate or preserve UID, or require an explicit identifier. |
| `agent_sandbox_gid` | `0` | Allocate or preserve GID, or require an explicit identifier. |
| `agent_sandbox_protected_paths` | `[]` | Existing canonical protected directory paths. |
| `agent_sandbox_debug` | `false` | Report non-sensitive verification results. |

Requires existing sudo, ACL and account-management utilities. Run as an
authorized administrator on the target host. This role removes only the exact legacy administrator grant in the
account-specific managed policy file. It does not remove arbitrary sudo policy, reconfigure SSH, terminate old processes, remove
old remote agents, or modify other accounts. A locked password and
disabled shell alone do not prevent SSH forwarding. Explicit inbound SSH
denial and retirement of legacy agents must be verified separately before
deployment. It does not protect against alternate paths to the same data,
host root, or runtime vulnerabilities. No automatic account or home deletion.
Do not run a runtime test against a live workstation.
