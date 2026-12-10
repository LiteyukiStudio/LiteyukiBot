# Workflows

These workflows are the executable CI and publishing contracts for v7.

- `ci.yaml` runs cross-platform quality, four-package builds, and isolated
  installs.
- `docker.yaml` builds and smoke-tests the root image on relevant pull requests and main pushes.
- `publish.yml` publishes the root package to PyPI by manual dispatch only.
- `publish-plugins.yaml` publishes kernel, Cordis, and adapter-onebot to PyPI
  by manual dispatch only. Both PyPI workflows reject Alpha versions.
- `alpha-release.yaml` creates the signed, no-PyPI Alpha bundle from a
  `v7.0.0a*` tag after staged bundle verification. Manual runs default to an
  unsigned rehearsal. An explicit publishing dispatch requires an existing
  RC or stable tag that exactly matches the checkout version.

Keep tag patterns, trusted-publisher environments, `scripts/check_release.py`,
`scripts/alpha_release.py`, and `docs/development/releasing.md` synchronized.
Never add publishing tokens or weaken isolated wheel verification.
