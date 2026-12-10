# v7 Release Bundle Procedure

Alpha15 is a signed GitHub Release bundle. It is not uploaded to PyPI. The
release identity is `v7.0.0a15`, and the bundle contains exactly these four
lockstep distributions:

| Component | Distribution | Source |
| --- | --- | --- |
| `root` | `liteyukibot-v7` | `.` |
| `kernel` | `liteyukibot-v7-kernel` | `packages/kernel` |
| `cordis` | `liteyukibot-v7-cordis` | `packages/cordis` |
| `adapter-onebot` | `liteyukibot-v7-adapter-onebot` | `packages/adapter-onebot` |

The canonical identities, tags, dependency pins, verifier commands, and
manifest order live in `scripts/release_registry.py`. The root project version
determines the bundle tag. All four project versions and all internal
dependency pins must match it.

## Local Qualification

Use CPython 3.14 and uv:

```bash
uv sync --locked --all-packages
uv run liteyuki --workspace tmp/release-workspace init
uv run liteyuki --workspace tmp/release-workspace check
uv run ruff check src tests scripts packages
uv run mypy
uv run pytest --cov --cov-report=term-missing
uv build --all-packages --out-dir dist/workspace --clear
uv run python -m scripts.run_kernel_install
uv run python -m scripts.run_cordis_install
uv run python -m scripts.run_onebot_adapter_install
uv run python -m scripts.run_tool_install_smoke
```

`uv run python scripts/check_release.py` and
`uv run --group release python -m scripts.alpha_release check-source` must pass
before building the bundle. The CI workflow is the authoritative complete
sequence; the Alpha workflow repeats the source, build, manifest, signature,
offline install, and verification gates.

## Candidate Rehearsal

Set the candidate version and exact first-party dependency pins in the four
project files of a local or review ref. Refresh `uv.lock` and run the same
qualification steps. Manually dispatching `alpha-release.yaml` for that ref
with `publish` left unchecked checks the assembled, unsigned bundle without
signing, pushing a tag, or creating any public release. Its build and
verification also run locally:

```bash
bundle=$(mktemp -d)
uv build --all-packages --out-dir "$bundle"
uv export --locked --all-packages --no-dev --no-emit-workspace --format requirements.txt \
  --output-file "$bundle/dependencies.requirements.txt"
uv run --no-project --with pip python -m pip wheel \
  --requirement "$bundle/dependencies.requirements.txt" --wheel-dir "$bundle" --no-deps
uv run --locked --group release python -m scripts.alpha_release generate --dist "$bundle"
uv run --locked --group release python -m scripts.alpha_release check-artifacts --bundle "$bundle"
uv run --locked python -m scripts.run_alpha_bundle_installs --bundle "$bundle"
```

`check-artifacts` checks integrity and contents, not who built the bundle. Use
the signed `verify` command for release assets. A rehearsal is not a signed
release and does not authorize publication or attest to other platforms.

## Signed GitHub Publication

After release approval, create the exact version tag at the qualified commit.
RC and stable tags do not publish automatically. Dispatch `alpha-release.yaml`
on the existing tag with `publish` checked. A branch ref, unsupported release
kind, or tag that disagrees with the checkout's project metadata fails before
signing. The workflow verifies the signature and the isolated wheel installs
before creating the release. RCs are marked prerelease. PyPI publication is a
separate workflow and is not part of this procedure.

## Verify And Install A Downloaded Bundle

Download all attached bundle assets into an empty directory outside the
checkout. Do not include GitHub's automatically generated Source code
archives. In a trusted checkout of the official LiteyukiBot repository,
select the exact release tag. The verifier reads the expected version from
that checkout rather than from the downloaded files or an installed package.
Use Python 3.14 and a separately installed, trusted `sigstore` CLI on `PATH`.
No LiteyukiBot installation or `uv sync` is needed to verify the bundle.

```bash
tag=v7.0.0  # Use the tag of the downloaded release.
bundle=/absolute/path/to/downloaded-assets
git switch --detach "refs/tags/$tag" &&
  python3.14 -E -S scripts/alpha_release.py verify --bundle "$bundle" --tag "$tag"
```

Only after verification succeeds, install from that same verified directory on
a platform supported by the release's bundled wheels:

```bash
uv tool install --offline --no-cache --no-index --no-build --python 3.14 \
  --find-links "$bundle" "$bundle/liteyukibot_v7-${tag#v}-py3-none-any.whl"
```

## Bundle Rules

Build only the four first-party project directories. Prepare runtime dependency
wheels while network access is available, including wheels built from locked
source distributions if needed. Generate the canonical manifest and SBOM, sign
`artifacts.manifest.json` with Sigstore, copy the bundle outside the checkout,
and run `scripts.run_alpha_bundle_installs`. The verifiers use fresh, isolated
environments with no network, shared cache, index, or source builds.
Do not include old Broker, runtime, NoneBot, Satori, WebUI, Agent, LYF, native
IPC, or example artifacts.

Both PyPI workflows retain `--reject-alpha` and exclude Alpha tag patterns at
the trigger; no Alpha tag may publish to PyPI.
Any future stable publication needs matching trusted-publisher configuration,
an exact registry identity, and explicit release review.

## SnowLuma Provenance

The OneBot adapter is an independently written protocol client and does not
bundle SnowLuma source, native addons, or assets. Its README links the external
project and states that LiteyukiBot is not affiliated with or endorsed by it.
If future code copies or derives from SnowLuma, preserve the complete upstream
license and notices separately and obtain any required written permission
before public distribution. Do not package the proprietary native addon.
