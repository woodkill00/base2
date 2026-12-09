# Cheap preflight for Base2

Run before starting an expensive release or image build. This is a diagnostic,
not a new pass condition, an inherited result, or a replacement for any of the
existing 134 checks.

From a clean local checkout with the same Python 3.12 Django dependencies:
```sh
python3 tools/base2-cheap-preflight/preflight.py \
  --head "$(git rev-parse HEAD)" --base "$(git rev-parse origin/main)" \
  --django-python .venv-django/bin/python
```

The early checks are the exact production-readiness contract command and the
same Django unit suite/configuration and 60% coverage floor as the official
backend job. The Django test setting uses in-memory SQLite, and report files
are temporary. Django integration tests and release changed-line coverage
remain separate. One may run a single known scope using the repeatable
`--check` selector. No Docker, browser installation, deploy or retry dispatch.
Each check records a safe result, boundaries, exit code, and its exact source
binding; wrong/dirty source, manifest divergence, missing execution, timeouts
and failures are never reported as passed. Keep the established gate and use
existing scoped CI evidence for further diagnostics.
