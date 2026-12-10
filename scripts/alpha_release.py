"""Build and verify the lockstep release bundle."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

try:
    from scripts.bundles import (
        BUNDLE_BASELINE,
        BUNDLE_LOCK_NAME,
        BUNDLE_MANIFEST_NAME,
        BUNDLE_SBOM_NAME,
        BUNDLE_SIGNATURE_NAME,
        BUNDLE_TAG,
        BUNDLE_VERSION,
        BundleError,
        artifact_records,
        canonical_json,
        read_canonical_json,
        sha256_file,
    )
    from scripts.bundles import check_artifacts as check_offline_artifacts
    from scripts.bundles import verify_bundle as verify_offline_bundle
except ModuleNotFoundError:  # pragma: no cover - exercised by direct script execution
    from bundles import (  # type: ignore[import-not-found, no-redef]
        BUNDLE_BASELINE,
        BUNDLE_LOCK_NAME,
        BUNDLE_MANIFEST_NAME,
        BUNDLE_SBOM_NAME,
        BUNDLE_SIGNATURE_NAME,
        BUNDLE_TAG,
        BUNDLE_VERSION,
        BundleError,
        artifact_records,
        canonical_json,
        read_canonical_json,
        sha256_file,
    )
    from bundles import check_artifacts as check_offline_artifacts  # type: ignore[no-redef]
    from bundles import verify_bundle as verify_offline_bundle  # type: ignore[no-redef]

try:
    from scripts.release_registry import (
        ReleaseRegistryError,
        WorkspaceComponent,
        WorkspaceRegistry,
        normalize_distribution_name,
        resolve_workspace_registry,
        validate_first_party_pins,
    )
except ModuleNotFoundError:  # pragma: no cover - exercised by direct script execution
    from release_registry import (  # type: ignore[import-not-found, no-redef]
        ReleaseRegistryError,
        WorkspaceComponent,
        WorkspaceRegistry,
        normalize_distribution_name,
        resolve_workspace_registry,
        validate_first_party_pins,
    )


class AlphaReleaseError(BundleError):
    """Raised when a release bundle does not satisfy its contract."""


ALPHA_VERSION = BUNDLE_VERSION
ALPHA_TAG = BUNDLE_TAG
MANIFEST_NAME = BUNDLE_MANIFEST_NAME
LOCK_NAME = BUNDLE_LOCK_NAME
SBOM_NAME = BUNDLE_SBOM_NAME
SIGNATURE_NAME = BUNDLE_SIGNATURE_NAME
BASELINE: Mapping[str, int] = BUNDLE_BASELINE
AlphaComponent = WorkspaceComponent
_REGISTRY = resolve_workspace_registry(Path(__file__).resolve().parents[1])
RELEASE_COMPONENTS: tuple[AlphaComponent, ...] = _REGISTRY.alpha_bundle_components

SignatureVerifier = Callable[[Path, Path, str], None]


def validate_source_registry(root: Path) -> WorkspaceRegistry:
    """Check the workspace inventory, lockstep version, and exact internal pins."""
    try:
        registry = resolve_workspace_registry(root)
        validate_first_party_pins(registry)
    except ReleaseRegistryError as error:
        raise AlphaReleaseError(str(error)) from error
    return registry


def _validate_artifact_set(
    records: Sequence[Mapping[str, object]],
    components: Sequence[AlphaComponent] = RELEASE_COMPONENTS,
) -> None:
    expected = {normalize_distribution_name(component.distribution): component for component in components}
    observed: dict[str, set[str]] = {distribution: set() for distribution in expected}
    for record in records:
        distribution = record.get("distribution")
        version = record.get("version")
        kind = record.get("kind")
        if not isinstance(distribution, str) or not isinstance(version, str) or not isinstance(kind, str):
            raise AlphaReleaseError("manifest artifact has invalid metadata")
        normalized = normalize_distribution_name(distribution)
        component = expected.get(normalized)
        if component is not None and version != component.release_version:
            raise AlphaReleaseError(f"{distribution} artifact has the wrong release version")
        if normalized in observed:
            observed[normalized].add(kind)
    for component in components:
        kinds = observed[normalize_distribution_name(component.distribution)]
        if "wheel" not in kinds:
            raise AlphaReleaseError(f"bundle is missing a wheel for {component.distribution}")
        if component.requires_sdist and "sdist" not in kinds:
            raise AlphaReleaseError(f"bundle is missing a source distribution for {component.distribution}")


def create_manifest(root: Path, dist: Path) -> Path:
    """Write a canonical manifest for the release defined by the source metadata."""

    registry = validate_source_registry(root)
    version = registry.by_component_id["root"].release_version
    components_for_release = registry.alpha_bundle_components
    records = artifact_records(dist)
    _validate_artifact_set(records, components_for_release)
    components: list[dict[str, object]] = []
    for component in components_for_release:
        components.append(
            {
                "id": component.component_id,
                "distribution": component.distribution,
                "version": component.release_version,
                "license": component.license,
                "reserved": component.reserved,
                "independent": component.independent,
            }
        )
    lock_path = dist / LOCK_NAME
    if lock_path.exists():
        try:
            lock_payload = json.loads(lock_path.read_bytes())
        except (OSError, json.JSONDecodeError) as error:
            raise AlphaReleaseError("dependency lock is not valid JSON") from error
        if not isinstance(lock_payload, dict) or lock_payload.get("schema_version") != 1:
            raise AlphaReleaseError("dependency lock schema is unsupported")
        locked_records = lock_payload.get("artifacts")
        if not isinstance(locked_records, list) or not all(isinstance(record, dict) for record in locked_records):
            raise AlphaReleaseError("dependency lock artifacts are invalid")
        if {
            tuple(cast(dict[str, object], record).get(field) for field in ("filename", "bytes", "sha256"))
            for record in locked_records
        } != {
            tuple(record.get(field) for field in ("filename", "bytes", "sha256")) for record in records
        }:
            raise AlphaReleaseError("dependency lock does not cover the staged artifact set")
        if lock_path.read_bytes() != canonical_json(lock_payload):
            raise AlphaReleaseError("dependency lock is not canonical UTF-8 JSON")
    else:
        lock_payload = {
            "schema_version": 1,
            "requirements": sorted(
                {
                    f"{record['distribution']}=={record['version']}"
                    for record in records
                    if record.get("kind") == "wheel"
                }
            ),
            "artifacts": records,
        }
        lock_path.write_bytes(canonical_json(lock_payload))
    payload: dict[str, object] = {
        "schema_version": 1,
        "release": {"tag": f"v{version}", "version": version},
        "baseline": dict(BASELINE),
        "components": components,
        "artifacts": records,
        "dependency_lock": {
            "filename": LOCK_NAME,
            "bytes": lock_path.stat().st_size,
            "sha256": sha256_file(lock_path),
        },
    }
    output = dist / MANIFEST_NAME
    output.write_bytes(canonical_json(payload))
    return output


def create_sbom(dist: Path) -> Path:
    """Write a deterministic CycloneDX inventory for the manifest's component set."""

    manifest = read_canonical_json(dist / MANIFEST_NAME)
    components = manifest["components"]
    records = manifest["artifacts"]
    assert isinstance(components, list) and isinstance(records, list)
    component_metadata = {
        item["distribution"]: item
        for item in components
        if isinstance(item, dict) and isinstance(item.get("distribution"), str)
    }
    bom_components: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for record in records:
        if not isinstance(record, dict):
            raise AlphaReleaseError("manifest artifact is invalid")
        distribution, version = record.get("distribution"), record.get("version")
        if not isinstance(distribution, str) or not isinstance(version, str):
            raise AlphaReleaseError("manifest artifact identity is invalid")
        if (distribution, version) in seen:
            continue
        seen.add((distribution, version))
        component = component_metadata.get(distribution, {})
        license_value = component.get("license")
        license_entry = (
            {"name": license_value}
            if isinstance(license_value, str) and license_value.startswith("LicenseRef-")
            else {"id": license_value}
            if isinstance(license_value, str)
            else None
        )
        bom_components.append(
            {
                "type": "library",
                "name": distribution,
                "version": version,
                "licenses": [{"license": license_entry}] if license_entry is not None else [],
                "properties": [{"name": "liteyuki:reserved", "value": "true"}]
                if component.get("reserved")
                else [],
            }
        )
    payload = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1, "components": bom_components}
    output = dist / SBOM_NAME
    output.write_bytes(canonical_json(payload))
    return output


def _verify_manifest_shape(manifest: Mapping[str, object], *, tag: str) -> list[Mapping[str, object]]:
    if manifest.get("schema_version") != 1 or manifest.get("baseline") != dict(BASELINE):
        raise AlphaReleaseError("manifest schema or configuration baseline does not match this release")
    release = manifest.get("release")
    if release != {"tag": tag, "version": ALPHA_VERSION}:
        raise AlphaReleaseError("manifest release tag or version is invalid")
    components = manifest.get("components")
    if not isinstance(components, list):
        raise AlphaReleaseError("manifest components are invalid")
    expected_components = {component.component_id: component for component in RELEASE_COMPONENTS}
    expected = {component_id: component.distribution for component_id, component in expected_components.items()}
    observed: dict[str, str] = {}
    observed_ids: list[str] = []
    for component in components:
        if not isinstance(component, dict):
            raise AlphaReleaseError("manifest component is invalid")
        component_id, distribution = component.get("id"), component.get("distribution")
        if not isinstance(component_id, str) or not isinstance(distribution, str):
            raise AlphaReleaseError("manifest component identity is invalid")
        observed[component_id] = distribution
        observed_ids.append(component_id)
    if observed != expected:
        raise AlphaReleaseError("manifest component inventory does not match this release")
    if len(components) != len(expected) or tuple(observed_ids) != tuple(expected_components):
        raise AlphaReleaseError("manifest component inventory contains duplicates")
    for component in components:
        if not isinstance(component, dict):
            raise AlphaReleaseError("manifest component is invalid")
        component_id = cast(str, component["id"])
        expected_component = expected_components[component_id]
        if (
            component.get("version") != expected_component.release_version
            or component.get("reserved") is not expected_component.reserved
        ):
            raise AlphaReleaseError("manifest component version or reserved state is invalid")
        if component.get("independent") is not expected_component.independent:
            raise AlphaReleaseError("manifest component independent state is invalid")
        if not isinstance(component.get("license"), str):
            raise AlphaReleaseError("manifest component license is invalid")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not all(isinstance(record, dict) for record in artifacts):
        raise AlphaReleaseError("manifest artifacts are invalid")
    return [cast(Mapping[str, object], record) for record in artifacts]


def check_artifacts(bundle: Path, *, tag: str = ALPHA_TAG) -> None:
    """Validate locally built artifacts for an unsigned rehearsal."""
    try:
        checked = check_offline_artifacts(bundle, tag=tag)
        _verify_manifest_shape(checked.manifest, tag=tag)
        _validate_artifact_set(checked.artifact_records)
    except BundleError as error:
        raise AlphaReleaseError(str(error)) from error


def verify_bundle(
    bundle: Path,
    *,
    tag: str = ALPHA_TAG,
    sigstore_command: str = "sigstore",
    signature_verifier: SignatureVerifier | None = None,
) -> None:
    """Verify the current release's signed bundle."""
    try:
        verified = verify_offline_bundle(
            bundle,
            tag=tag,
            sigstore_command=sigstore_command,
            signature_verifier=signature_verifier,
        )
        _verify_manifest_shape(verified.manifest, tag=tag)
        _validate_artifact_set(verified.artifact_records)
    except BundleError as error:
        raise AlphaReleaseError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check-source")
    check.add_argument("--root", type=Path, default=Path.cwd())
    generate = commands.add_parser("generate")
    generate.add_argument("--root", type=Path, default=Path.cwd())
    generate.add_argument("--dist", type=Path, required=True)
    artifacts = commands.add_parser("check-artifacts", help="check the output of a local unsigned rehearsal")
    artifacts.add_argument("--bundle", type=Path, required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--tag", default=ALPHA_TAG)
    verify.add_argument("--sigstore-command", default="sigstore")
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.command == "check-source":
        validate_source_registry(args.root.resolve())
        return 0
    if args.command == "generate":
        dist = args.dist.resolve()
        create_manifest(args.root.resolve(), dist)
        create_sbom(dist)
        return 0
    if args.command == "verify":
        verify_bundle(args.bundle.resolve(), tag=args.tag, sigstore_command=args.sigstore_command)
        return 0
    if args.command == "check-artifacts":
        check_artifacts(args.bundle.resolve())
        return 0
    raise AssertionError(f"unexpected command {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
