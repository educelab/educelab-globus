# Globus API behavior notes

Developer reference for Globus Transfer/Auth behavior this package depends on.
Not part of the user docs. Entries marked *verified* were confirmed against
real endpoints; record the date when adding or re-checking one.

## Transfer tasks

- **Filter rules are limited and task-wide.** A task accepts at most 20
  `filter_rules`. They apply to every recursive item in the task and are never
  applied to file items. This is why `plan.build_plan` only delegates subtrees
  whose rule lists are identical. *(verified 2026-10-23)*
- **Filter rules match basenames at every depth**, and an excluded directory is
  pruned (its contents are never considered, rsync-style). *(verified
  2026-10-23)*
- **Transfers create missing destination parents** for both recursive and file
  items. An item's destination does not need to exist beforehand. *(verified
  2026-10-23)*
- Empty source directories inside a recursive item are created on the
  destination, even when filter rules exclude all of their files. The client
  side of the planner copies this behavior so results don't depend on where a
  rule ran.
- A user can have at most 3 active tasks. `el-globus copy` always submits a
  single task and never splits an oversized one.

## `task_list`

- `status` is `ACTIVE` or `INACTIVE` until a task finishes. `INACTIVE` means
  it is stalled until the user acts, e.g. because credentials expired.
  `el-globus listtransfers` shows both.
- `nice_status` gives detail on an unfinished task: `OK`, `Queued`, or an error
  code such as `PERMISSION_DENIED` while Globus keeps retrying. It is null on
  finished tasks *(null on finished tasks verified 2026-12-16)*.
- **`source_base_path` and `destination_base_path` are null for tasks submitted
  by `el-globus copy`.** Some other tasks have them, percent-encoded, so
  `listtransfers` doesn't show paths. *(verified 2026-12-16)*
- It needs only the Transfer scope, so `listtransfers` logs in without probing
  any endpoint. *(verified 2026-12-16)*

## `get_task`

- Finished tasks can still be looked up. *(verified 2026-12-16)*
- A canceled task has `status` `FAILED` and a `fatal_error` with code
  `CANCELED`. `el-globus status` shows the code so a cancel can be told apart
  from a failure. *(verified 2026-12-16)*

## `cancel_task`

The result's `code` says what happened, and `el-globus cancel` reports each one
differently:

- `Canceled`: the task was canceled.
- `CancelAccepted`: the request was received, but the task hasn't stopped yet.
- `TaskComplete`: the task had already finished. This is a success response,
  not an error. *(verified 2026-12-16)*

An unknown task ID raises a `TransferAPIError`. *(verified 2026-12-16)*

## `operation_ls`

- Results are paged. A single call returns at most 100,000 entries, so large
  directories need `offset`/`limit` paging (`plan.ls_all`). A missing page
  loop truncates the listing without raising an error.
- The `filter` parameter supports `type:dir` (used when only subdirectories
  are needed) and `name:~glob`.

## `operation_mkdir`

*(all verified 2026-10-23)*

- Not recursive. A missing parent returns **404 NotFound**.
- An existing directory returns **502** with code
  `ExternalError.MkdirFailed.Exists`. `plan.mkdir_p` treats any code ending in
  `.Exists` as success.
- There is no batch filesystem API, so each directory needs its own call.

## Auth and endpoint access

The error cases `login.test_endpoints` handles when probing an endpoint with
`operation_ls`:

| Response | Meaning | Handling |
|---|---|---|
| code contains `GCDisconnected` | endpoint offline | fatal unless `ignore_offline` |
| `err.info.consent_required` | missing scopes, e.g. GCSv5 `data_access` | add the required scopes, log in again |
| `err.info.authorization_parameters` | session requirement (identity, domain, policy, MFA) | log in again with those params; give up if the same requirement comes back |
| code contains `LoginFailed` | identity rejected without structured params | force a plain login again |
| `AuthAPIError` with `invalid_grant` | cached tokens revoked or expired | force a new login |

- The SDK's local-server login flow needs to bind a local port and open a
  browser, so it fails in remote/headless sessions. Re-logins the SDK starts
  itself (e.g. after a token refresh fails) use the flow manager configured on
  the `UserApp`, which is why `_make_app` picks the command-line flow over SSH.
