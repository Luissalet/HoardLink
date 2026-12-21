# App source (`app_source`)

The installed version of an app for a Faustus that tests it on another machine, and a branch for the change it comes back with. Module
`hoard_link/hub/app_source.py`; no page of its own. Only the hub's page or the hub's own bearer token may use it.

| Route | Does |
|---|---|
| `GET /api/app-source/<app>` | `.tar.gz` of the app's last commit; the commit is in `X-App-Commit`. Uncommitted work does not travel |
| `POST /api/app-source/<app>/branch` | body `{branch, patch, message, base?}`: one commit on a new branch. The patch is tried on the current commit and then on `base`. Answers `{branch, commit, on, current, files, undo}`; 409 when it no longer fits, when the branch exists or when the app already has the change |
| `POST /api/app-source/<app>/branch/remove` | body `{branch, commit}`: removes the branch if it still points at that commit and no work folder has it open |

The branch is written through a separate index: files on disk, staged changes and the current branch stay as they are. The commit carries the
author of the commit it sits on.

## Tools

`hub_app_branch` and `hub_app_branch_remove`, the same two operations.

A patch may be up to 16 MB: when an app keeps its compiled page in its repository, the patch brings it along, so the branch works as it is.
