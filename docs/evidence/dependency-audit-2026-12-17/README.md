# Dependency audit repair, 17 December 2026

Carried out by Claude (Anthropic) working for Nouman Sameer, in a Linux sandbox with Python 3.12.3.

## Finding

On 17 December 2026 the `test` job of "Tests and container" failed on pull request 21 at the step "Audit pinned Python dependency closure". Lint and tests had passed. The same command failed locally against the lock on `main` (commit 500f0e6):

```text
$ pip-audit -r requirements-dev.lock --no-deps --disable-pip      # pip-audit 2.10.1
Found 1 known vulnerability in 1 package
Name   Version ID             Fix Versions
------ ------- -------------- ------------
mlflow 3.17.2  CVE-2026-53995 3.18.0
```

MLflow is a development and tracking dependency. It is not in `requirements-runtime.lock`, which the Dockerfile installs, so the container image does not contain it.

## Change

A clean virtual environment was built from the existing development lock, `mlflow` was upgraded to 3.18.2 and `scripts/lock_requirements.py` was run. The runtime lock did not change (30 pins). The development lock changed in four lines (101 to 102 pins):

| Package | Before | After |
|---|---|---|
| mlflow | 3.17.2 | 3.18.2 |
| mlflow-skinny | 3.17.2 | 3.18.2 |
| mlflow-tracing | 3.17.2 | 3.18.2 |
| python-multipart | not pinned | 0.0.36 (now required by mlflow-skinny) |

## Checks on the new lock

Run in a second, fresh environment installed with `pip install -r requirements-dev.lock && pip install --no-deps -e .`:

| Check | Result |
|---|---|
| `ruff check src tests scripts` | All checks passed |
| `ruff format --check src tests scripts` | 27 files already formatted |
| `pytest --cov=gridflex` | 62 passed, 85% coverage; 62 passed under the old lock too |
| `pip-audit -r requirements-dev.lock --no-deps --disable-pip` | No known vulnerabilities found |
| `pip-audit -r requirements-runtime.lock --no-deps --disable-pip` | No known vulnerabilities found |
| `npm ci --ignore-scripts` then `npm audit --audit-level=high` (Node 22) | found 0 vulnerabilities |

Not run locally: the Docker build, the dashboard integration test and Terraform validation. CI runs them on the pull request.
