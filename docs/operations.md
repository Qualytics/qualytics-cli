# Operations

Operations are the data processing workflows in Qualytics. The standard lifecycle is: **sync** (discover containers) then **profile** (generate AI managed checks) then **scan** (detect anomalies).

## Commands

| Command | Description |
|---------|-------------|
| `operations sync` | Trigger a sync operation (discover containers) |
| `operations profile` | Trigger a profile operation (generate AI managed checks) |
| `operations scan` | Trigger a scan operation (detect anomalies) |
| `operations materialize` | Trigger a materialize operation (computed containers) |
| `operations export` | Trigger an export operation (anomalies, checks, profiles) |
| `operations get` | Get operation details by `--id` |
| `operations list` | List operations, filterable by `--datastore-id`, `--type`, `--status` |
| `operations abort` | Abort a running operation by `--id` |

## Standard Lifecycle

### 1. Sync (discover containers)

```bash
qualytics operations sync --datastore-id 1
```

Discovers tables, views, and files in the datastore and creates container records.

### 2. Profile (generate AI managed checks)

```bash
qualytics operations profile --datastore-id 1

# AI Effort levels: off, low, medium, high, xhigh, max
qualytics operations profile --datastore-id 1 --ai-effort high
```

Profiles container data and generates AI managed checks based on statistical analysis.

### 3. Scan (detect anomalies)

```bash
qualytics operations scan --datastore-id 1

# Scan specific containers
qualytics operations scan --datastore-id 1 --container-names "orders,customers"

# Incremental scan (only new/updated records)
qualytics operations scan --datastore-id 1 --incremental

# Disable auto-resolution of passed anomalies (server default is on)
qualytics operations scan --datastore-id 1 --no-auto-resolve-passed-anomalies

# Start past a threshold: a full scan reads only rows whose incremental field
# is greater than it (and keeps each container's checkpoint)
qualytics operations scan --datastore-id 1 --greater-than-time 2026-12-01T00:00:00

# Fill {{ region }} placeholders in check filters and computed SQL
qualytics operations scan --datastore-id 1 --check-variable region=EU
```

Runs quality checks against the data and detects anomalies. When a scan
completes, open anomalies whose fingerprints no longer fail are auto-resolved
unless `--no-auto-resolve-passed-anomalies` is passed. Auto-resolution is
silently disabled for incremental scans and for scans with a starting
threshold, regardless of the flag.

`--greater-than-time` and `--greater-than-batch` are mutually exclusive.
`--check-variable NAME=VALUE` can be repeated; each value overrides the
default the container's additional metadata gives.

## Running in Background

By default, operations wait for completion. Use `--background` to return immediately:

```bash
qualytics operations scan --datastore-id 1 --background
```

## Multiple Datastores

Run operations across multiple datastores at once:

```bash
qualytics operations sync --datastore-id 1,2,3
```

## Monitoring Operations

```bash
# Check operation status
qualytics operations get --id 42

# List recent operations
qualytics operations list --datastore-id 1

# Filter by type and status
qualytics operations list --datastore-id 1 --type scan --status running

# Abort a running operation
qualytics operations abort --id 42
```

## Materialize

Materialize computed containers (execute their SQL and persist results):

```bash
qualytics operations materialize --datastore-id 1
```
