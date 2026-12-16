"""Quality checks service functions — export/import, UID, field stripping."""

import re
from pathlib import Path

import yaml

from ..api.client import QualyticsClient
from ..api.containers import get_container
from ..api.datastores import get_datastore
from ..api.quality_checks import (
    create_quality_check,
    get_quality_check,
    list_all_quality_checks,
    update_quality_check,
)
from ..services.containers import get_container_by_name, get_table_ids
from ..services.datastores import get_datastore_by_name
from ..services.rules import CROSS_REF_RULES
from ..utils.serialization import _SafeStringLoader

# ── Stable UID ────────────────────────────────────────────────────────────

_UID_KEY = "_qualytics_check_uid"

# Cross-reference rule types that use ref_container_id / ref_datastore_id
# (shared with the dbt and sheet-migration pipelines).
_CROSS_REF_RULES = CROSS_REF_RULES


def _slugify(text: str) -> str:
    """Lowercase, replace non-alnum with underscores, collapse multiples."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")


def generate_check_uid(container_name: str, rule_type: str, fields: list[str]) -> str:
    """Build a stable UID: container__rule_type__field1_field2."""
    parts = [_slugify(container_name), _slugify(rule_type)]
    if fields:
        parts.append("_".join(_slugify(f) for f in sorted(fields)))
    return "__".join(parts)


def check_filename(rule_type: str, fields: list[str]) -> str:
    """Build a git-friendly filename: rule_type__field(s).yaml."""
    parts = [_slugify(rule_type)]
    if fields:
        parts.append("_".join(_slugify(f) for f in sorted(fields)))
    return "__".join(parts) + ".yaml"


# ── Field stripping for portable export ───────────────────────────────────

# Fields to keep in the portable YAML (order matters for readability)
_PORTABLE_FIELD_ORDER = [
    "rule_type",
    "description",
    "container",
    "fields",
    "coverage",
    "filter",
    "anomaly_message_field",
    "properties",
    "impact_metrics",
    "tags",
    "status",
    "additional_metadata",
]


def strip_for_export(
    check: dict,
    *,
    containers_by_id: dict[int, dict] | None = None,
    datastores_by_id: dict[int, dict] | None = None,
) -> dict:
    """Convert an API response check into a portable, git-friendly dict."""
    containers_by_id = containers_by_id or {}
    datastores_by_id = datastores_by_id or {}
    container_name = ""
    if check.get("container"):
        container_name = check["container"].get("name", "")

    field_names = []
    if check.get("fields"):
        field_names = [f["name"] for f in check["fields"]]

    tag_names = []
    if check.get("global_tags"):
        tag_names = [t["name"] for t in check["global_tags"]]

    # Copy properties and resolve cross-references to names
    properties = dict(check.get("properties") or {})
    if check.get("rule_type") in _CROSS_REF_RULES:
        ref_container_id = properties.pop("ref_container_id", None)
        ref_container = containers_by_id.get(ref_container_id)
        if ref_container and ref_container.get("name"):
            properties["ref_container_name"] = ref_container["name"]
        elif ref_container_id is not None:
            properties["ref_container_id"] = ref_container_id

        ref_datastore_id = properties.pop("ref_datastore_id", None)
        ref_datastore = datastores_by_id.get(ref_datastore_id)
        if ref_datastore and ref_datastore.get("name"):
            properties["ref_datastore_name"] = ref_datastore["name"]
        elif ref_datastore_id is not None:
            properties["ref_datastore_id"] = ref_datastore_id

    portable: dict = {
        "rule_type": check.get("rule_type"),
        "description": check.get("description")
        or f"{check.get('rule_type', 'Quality')} quality check",
        "container": container_name,
        "fields": field_names,
        "coverage": check.get("coverage"),
        "filter": check.get("filter"),
        "anomaly_message_field": check.get("anomaly_message_field"),
        "properties": properties,
        "tags": tag_names,
        "status": check.get("status", "Active"),
        "additional_metadata": {},
    }

    # Inject stable UID into additional_metadata
    uid = generate_check_uid(container_name, check.get("rule_type", ""), field_names)
    portable["additional_metadata"][_UID_KEY] = uid

    # Preserve user-defined additional_metadata (minus internal tracking keys)
    if check.get("additional_metadata"):
        for k, v in check["additional_metadata"].items():
            if k not in ("from quality check id", "main datastore id"):
                portable["additional_metadata"][k] = v

    # Impact metrics travel with the check; left out when unset so exports of
    # checks without them stay unchanged.
    impact_metrics = [
        _portable_impact_metric(metric)
        for metric in check.get("impact_metrics") or []
        if isinstance(metric, dict)
    ]
    if impact_metrics:
        portable["impact_metrics"] = impact_metrics

    return {key: portable[key] for key in _PORTABLE_FIELD_ORDER if key in portable}


_IMPACT_METRIC_KEYS = ("id", "name", "pattern", "sql", "guided", "limit")


def _portable_impact_metric(metric: dict) -> dict:
    """Keep an impact metric's definition, dropping unset keys for a tidy YAML."""
    return {
        key: metric[key] for key in _IMPACT_METRIC_KEYS if metric.get(key) is not None
    }


# ── Directory-based export ────────────────────────────────────────────────


def export_checks_to_directory(
    checks: list[dict],
    output_dir: str,
    *,
    containers_by_id: dict[int, dict] | None = None,
    datastores_by_id: dict[int, dict] | None = None,
) -> dict[str, int]:
    """Write one YAML file per check, organized by container.

    Returns {"exported": N, "containers": M, "duplicate_uids": {uid: [paths]}}.

    ``duplicate_uids`` names exported files that share an upsert UID. A check
    without its own ``_qualytics_check_uid`` gets the generated
    container__rule__fields UID, which collides for same-shaped checks — and
    the importer upserts on UID, so each colliding set would fold into ONE
    check on import, later files silently overwriting earlier ones. Callers
    must surface this.
    """
    base = Path(output_dir)
    containers_seen: set[str] = set()
    # Track filenames per container to handle duplicates
    used_filenames: dict[str, set[str]] = {}
    uid_files: dict[str, list[str]] = {}
    exported = 0

    for check in checks:
        portable = strip_for_export(
            check,
            containers_by_id=containers_by_id,
            datastores_by_id=datastores_by_id,
        )
        container = portable["container"] or "_no_container"
        container_slug = (
            _slugify(container) if container != "_no_container" else container
        )
        containers_seen.add(container_slug)

        container_dir = base / container_slug
        container_dir.mkdir(parents=True, exist_ok=True)

        fname = check_filename(
            portable["rule_type"] or "unknown",
            portable["fields"],
        )

        # Deduplicate filenames within a container
        if container_slug not in used_filenames:
            used_filenames[container_slug] = set()
        if fname in used_filenames[container_slug]:
            stem = fname.rsplit(".yaml", 1)[0]
            counter = 2
            while f"{stem}_{counter}.yaml" in used_filenames[container_slug]:
                counter += 1
            fname = f"{stem}_{counter}.yaml"
        used_filenames[container_slug].add(fname)

        file_path = container_dir / fname
        with open(file_path, "w") as f:
            yaml.safe_dump(
                portable,
                f,
                default_flow_style=False,
                sort_keys=False,
                allow_unicode=True,
            )
        uid = portable["additional_metadata"].get(_UID_KEY)
        if uid:
            uid_files.setdefault(uid, []).append(f"{container_slug}/{fname}")
        exported += 1

    return {
        "exported": exported,
        "containers": len(containers_seen),
        "duplicate_uids": {
            uid: files for uid, files in uid_files.items() if len(files) > 1
        },
    }


def get_quality_check_reference_maps(
    client: QualyticsClient, checks: list[dict]
) -> tuple[dict[int, dict], dict[int, dict]]:
    """Fetch the assets needed to replace cross-environment reference IDs."""
    containers_by_id: dict[int, dict] = {}
    datastores_by_id: dict[int, dict] = {}
    for check in checks:
        properties = check.get("properties") or {}
        ref_container_id = properties.get("ref_container_id")
        if (
            isinstance(ref_container_id, int)
            and ref_container_id not in containers_by_id
        ):
            containers_by_id[ref_container_id] = get_container(client, ref_container_id)
        ref_datastore_id = properties.get("ref_datastore_id")
        if (
            isinstance(ref_datastore_id, int)
            and ref_datastore_id not in datastores_by_id
        ):
            datastores_by_id[ref_datastore_id] = get_datastore(client, ref_datastore_id)
    return containers_by_id, datastores_by_id


# ── Directory-based import ────────────────────────────────────────────────


def load_checks_from_directory(input_dir: str) -> list[dict]:
    """Read all YAML check files from a directory tree."""
    base = Path(input_dir)
    checks: list[dict] = []
    for yaml_file in sorted(base.rglob("*.yaml")):
        with open(yaml_file) as f:
            data = yaml.load(f, Loader=_SafeStringLoader)
        if isinstance(data, dict) and "rule_type" in data:
            data["_source_file"] = str(yaml_file.relative_to(base))
            checks.append(data)
    return checks


def _build_uid_lookup(
    client: QualyticsClient, datastore_id: int, uid_key: str = _UID_KEY
) -> dict[str, int]:
    """Build a mapping of upsert key → check_id for a datastore.

    ``uid_key`` names the additional_metadata key that identifies a check
    across runs — ``_qualytics_check_uid`` for the export/import and dbt
    flows, ``legacy_check_id`` for sheet migrations (whose client-owned key
    doubles as the upsert identity, keeping internal keys out of the UI).
    """
    existing = list_all_quality_checks(client, datastore_id)
    lookup: dict[str, int] = {}
    for check in existing:
        meta = check.get("additional_metadata") or {}
        uid = meta.get(uid_key)
        if uid is not None:
            lookup[str(uid)] = check["id"]
    return lookup


def _user_ref(value):
    """Normalize an optional user-id reference; zero clears nullable references."""
    if value is None:
        return ...  # sentinel: caller should not include the key
    return value if value else None


def _owner_ref(value):
    """Normalize an owner id; the API does not support clearing ownership."""
    if value is None:
        return ...
    if value <= 0:
        raise ValueError("owner_id must be a positive user ID")
    return value


def _build_create_payload(check: dict, container_id: int) -> dict:
    """Convert a portable check dict into a POST /quality-checks payload."""
    payload = {
        "container_id": container_id,
        "rule": check.get("rule_type") or check.get("rule", ""),
        "description": check.get("description") or "Imported quality check",
        "fields": check.get("fields") or [],
        "coverage": check.get("coverage"),
        "filter": check.get("filter"),
        "properties": check.get("properties") or {},
        "tags": check.get("tags") or [],
        "additional_metadata": check.get("additional_metadata") or {},
        "status": check.get("status", "Active"),
    }
    owner = _owner_ref(check.get("owner_id"))
    if owner is not ...:
        payload["owner_id"] = owner
    assignee = _user_ref(check.get("default_anomaly_assignee_id"))
    if assignee is not ...:
        payload["default_anomaly_assignee_id"] = assignee
    if "anomaly_message_field" in check:
        payload["anomaly_message_field"] = check["anomaly_message_field"]
    if check.get("impact_metrics"):
        payload["impact_metrics"] = check["impact_metrics"]
    return payload


def _build_update_payload(check: dict) -> dict:
    """Convert a portable check dict into a PUT /quality-checks/{id} payload."""
    payload = {
        "description": check.get("description") or "Imported quality check",
        "fields": check.get("fields") or [],
        "coverage": check.get("coverage"),
        "filter": check.get("filter"),
        "properties": check.get("properties") or {},
        "tags": check.get("tags") or [],
        "additional_metadata": check.get("additional_metadata") or {},
        "status": check.get("status", "Active"),
    }
    owner = _owner_ref(check.get("owner_id"))
    if owner is not ...:
        payload["owner_id"] = owner
    assignee = _user_ref(check.get("default_anomaly_assignee_id"))
    if assignee is not ...:
        payload["default_anomaly_assignee_id"] = assignee
    if "anomaly_message_field" in check:
        payload["anomaly_message_field"] = check["anomaly_message_field"]
    # Omitted, the API keeps the stored metrics; an explicit empty list clears them.
    if "impact_metrics" in check:
        payload["impact_metrics"] = check["impact_metrics"] or None
    return payload


def merge_quality_check_update(existing: dict, changes: dict) -> dict:
    """Merge a partial portable definition over the current API response."""
    current_tags = existing.get("global_tags") or existing.get("tags") or []
    merged = {
        "description": existing.get("description"),
        "fields": [
            field["name"] if isinstance(field, dict) else field
            for field in existing.get("fields") or []
        ],
        "coverage": existing.get("coverage"),
        "filter": existing.get("filter"),
        "anomaly_message_field": existing.get("anomaly_message_field"),
        "properties": existing.get("properties") or {},
        "tags": [tag["name"] if isinstance(tag, dict) else tag for tag in current_tags],
        "additional_metadata": existing.get("additional_metadata") or {},
        "status": existing.get("status") or "Active",
    }
    merged.update(changes)
    return merged


def resolve_quality_check_references(
    client: QualyticsClient, check: dict, datastore_id: int
) -> dict:
    """Resolve portable cross-reference names for a target datastore."""
    resolved = dict(check)
    properties = resolved.get("properties")
    if not isinstance(properties, dict):
        return resolved

    properties = dict(properties)
    ref_datastore_name = properties.pop("ref_datastore_name", None)
    if ref_datastore_name and "ref_datastore_id" not in properties:
        datastore = get_datastore_by_name(client, ref_datastore_name)
        if not datastore:
            raise ValueError(f"Referenced datastore '{ref_datastore_name}' not found")
        properties["ref_datastore_id"] = datastore["id"]

    ref_container_name = properties.pop("ref_container_name", None)
    if ref_container_name and "ref_container_id" not in properties:
        reference_datastore_id = properties.get("ref_datastore_id", datastore_id)
        container = get_container_by_name(
            client, reference_datastore_id, ref_container_name
        )
        if not container:
            raise ValueError(
                f"Referenced container '{ref_container_name}' not found in datastore"
            )
        properties["ref_container_id"] = container["id"]

    resolved["properties"] = properties
    return resolved


def import_checks_to_datastore(
    client: QualyticsClient,
    datastore_id: int,
    checks: list[dict],
    *,
    dry_run: bool = False,
    pending_containers: set[str] | None = None,
    uid_key: str = _UID_KEY,
) -> dict[str, int | list]:
    """Import checks to a single datastore with upsert logic.

    Returns {created: N, updated: N, failed: N, errors: [...], failures: [...]}.

    ``errors`` is one human-readable line per failure, for printing.
    ``failures`` carries the same information structured as
    ``{"source": ..., "reason": ...}`` so callers can log or report which
    check failed and why without parsing the strings back apart.

    ``pending_containers`` names containers an earlier phase of the same run
    will have created by the time checks import for real (e.g. `migrate
    apply`'s computed containers). Only a dry run consults it — a check
    targeting one counts as a create instead of a spurious "container not
    found"; a real run resolves against the live listing, where those
    containers already exist.
    """
    # Resolve container names → IDs
    table_ids = get_table_ids(client=client, datastore_id=datastore_id)
    if table_ids is None:
        reason = f"Could not resolve containers for datastore {datastore_id}"
        return {
            "created": 0,
            "updated": 0,
            "failed": len(checks),
            "errors": [reason],
            "failures": [
                {"source": check.get("_source_file", "unknown"), "reason": reason}
                for check in checks
            ],
            "outcomes": [],
        }

    # Build UID lookup for upsert matching
    uid_lookup = _build_uid_lookup(client, datastore_id, uid_key)

    created = 0
    updated = 0
    failed = 0
    errors: list[str] = []
    failures: list[dict] = []
    # One entry per successful write — the per-check receipt callers can log:
    # {source, action: created|updated, id, container_id, check}. Dry runs
    # leave it empty (nothing was written).
    outcomes: list[dict] = []

    # Build reverse lookup for validating container_id when provided directly
    id_to_name = {v: k for k, v in table_ids.items()}

    for check in checks:
        source = check.get("_source_file", "unknown")

        # Support both container name (portable format) and container_id (API format)
        container_id = check.get("container_id")
        if container_id is not None:
            if container_id not in id_to_name:
                reason = (
                    f"Container ID {container_id} not found in datastore {datastore_id}"
                )
                errors.append(f"{reason} ({source})")
                failures.append({"source": source, "reason": reason})
                failed += 1
                continue
        else:
            container_name = check.get("container", "")
            container_id = table_ids.get(container_name)
            if container_id is None:
                if dry_run and container_name in (pending_containers or ()):
                    # The container phase of this run will create it; the
                    # check can only be a create, never an update.
                    created += 1
                    continue
                reason = (
                    f"Container '{container_name}' not found in datastore "
                    f"{datastore_id}"
                )
                errors.append(f"{reason} ({source})")
                failures.append({"source": source, "reason": reason})
                failed += 1
                continue

        uid = (check.get("additional_metadata") or {}).get(uid_key)
        uid = str(uid) if uid is not None else None

        if dry_run:
            if uid and uid in uid_lookup:
                updated += 1
            else:
                created += 1
            continue

        try:
            resolved_check = resolve_quality_check_references(
                client, check, datastore_id
            )
            if uid and uid in uid_lookup:
                # Update existing check
                existing_id = uid_lookup[uid]
                existing = get_quality_check(client, existing_id)
                update_source = merge_quality_check_update(existing, resolved_check)
                payload = _build_update_payload(update_source)
                update_quality_check(client, existing_id, payload)
                updated += 1
                outcomes.append(
                    {
                        "source": source,
                        "action": "updated",
                        "id": existing_id,
                        "container_id": container_id,
                        "check": check,
                    }
                )
            else:
                # Create new check
                payload = _build_create_payload(resolved_check, container_id)
                result = create_quality_check(client, payload)
                created += 1
                # Register UID for subsequent duplicate detection within this run
                if uid:
                    uid_lookup[uid] = result["id"]
                outcomes.append(
                    {
                        "source": source,
                        "action": "created",
                        "id": result["id"],
                        "container_id": container_id,
                        "check": check,
                    }
                )
        except Exception as e:
            errors.append(f"Failed on '{source}': {e}")
            failures.append({"source": source, "reason": str(e)})
            failed += 1

    return {
        "created": created,
        "updated": updated,
        "failed": failed,
        "errors": errors,
        "failures": failures,
        "outcomes": outcomes,
    }
