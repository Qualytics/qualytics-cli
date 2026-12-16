# Flows

Flows run actions (notifications, operations, anomaly updates, tickets, exports) when their trigger fires: an anomaly, an operation, a schedule, or a manual run. The `flows` commands list flows, run them on demand, switch them on or off, and follow their executions.

Creating and editing flows stays in the UI and the API. A flow names datastores, checks, teams and users by ID and can carry notification secrets, so it has no portable YAML form yet.

## Commands

| Command | Description |
|---------|-------------|
| `flows list` | List flows, filterable by name, datastore, trigger type, tag, and state |
| `flows get` | Get a flow by `--id`, with its trigger filters and actions |
| `flows activate` | Activate a flow by `--id` |
| `flows deactivate` | Deactivate a flow by `--id` |
| `flows execute` | Run a flow by `--id` now, optionally waiting for it to finish |
| `flows executions list` | List flow runs, newest first, one page at a time |
| `flows executions get` | Get a flow run by `--id`, with its action runs |
| `flows executions abort` | Abort a running flow run by `--id` |

Every command prints YAML by default and JSON with `--format json`. Status lines go to stderr, so stdout stays parseable.

## Listing flows

```bash
# Every flow
qualytics flows list

# Active flows triggered manually or on a schedule
qualytics flows list --active --trigger-type Manual,Schedule

# Flows touching datastore 12, as JSON
qualytics flows list --datastore-id 12 --format json

# Search by part of the name, or leave out the flows Qualytics manages
qualytics flows list --search nightly --user-managed
```

Filters: `--name` (exact), `--search` (part of the name, or the ID), `--datastore-id`, `--trigger-type` (`Anomaly`, `AnomalyStatusChange`, `Manual`, `Operation`, `PartitionScan`, `Schedule`), `--tag`, `--active` / `--deactivated`, and `--system-managed` / `--user-managed`. List options take comma-separated values.

## Activating and deactivating

```bash
qualytics flows deactivate --id 42
qualytics flows activate --id 42
```

A deactivated flow keeps its trigger and actions, but its trigger no longer runs it. See [Permissions](#permissions) for who can do this.

## Running a flow

```bash
# Start the run and return at once
qualytics flows execute --id 42

# Wait for the run to finish; exit 1 unless it succeeds
qualytics flows execute --id 42 --wait --timeout 600
```

`execute` runs the flow whatever its trigger. A deactivated flow is refused (HTTP 403). With `--wait`, the CLI prints the new execution ID, polls the run every `--poll-interval` seconds (default 5) and stops after `--timeout` seconds (default 1800), even when the poll interval is longer. A run still going at the timeout, or a status check that fails, exits 1 and prints the command to check the run later.

## Permissions

These commands follow the same rules as the UI. Admins can do all of them.

- **Deactivate a flow or abort a run**: Editor on every datastore the flow touches.
- **Activate or execute a flow**: Editor, plus the operation grant (Sync, Profile, Scan, Export or Materialize) for every operation action in the flow, on that action's datastore. Without it the request is refused (HTTP 403) before anything runs.
- **Global Export actions**: activating, deactivating or executing a flow with a Global Export of check templates needs the Manager or Admin role; activating, deactivating or executing one with a Global Export of the Access Report needs Admin.
- **System-managed flows**: Admin only.

## Flow runs

```bash
# The 20 latest runs of flow 42
qualytics flows executions list --flow-id 42 --size 20

# Failed runs created on a given day
qualytics flows executions list --result failure --created 2026-12-16

# One run, with each action's result
qualytics flows executions get --id 9001

# Stop a run and the operations its actions started
qualytics flows executions abort --id 9001
```

`executions list` returns one page (`--page`, `--size` up to 100) and prints the total on stderr. `--result` takes `success`, `failure`, `aborted` and `running`.

## CI example

```bash
# Run a flow after a deployment and fail the job when it fails
qualytics flows execute --id "$FLOW_ID" --wait --timeout 900 --format json > flow-run.json
```
