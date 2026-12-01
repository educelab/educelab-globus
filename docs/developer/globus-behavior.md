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
