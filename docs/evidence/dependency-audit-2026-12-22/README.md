# Dependency audit repair and exception, 22 December 2026

Prepared by Claude (Anthropic) working for Nouman Sameer, in a Linux sandbox with Python 3.12.3 and Node 22. The owner approved the exception on 22 December 2026. Times are UTC.

## Findings

Both audits passed on 20 December 2026 on pull requests 13 and 20, which leave the lock files as they are on `main`. On 22 December the `test` job of "Tests and container" failed on pull request 23 (run 51) at "Audit pinned Python dependency closure", after install, Ruff and pytest had passed. Between 19:20 and 19:23 the commands reported this against `main` (commit f4ed9b2); the output is abridged:

```text
$ pip-audit -r requirements-dev.lock --no-deps --disable-pip      # pip-audit 2.10.1
Name     Version ID              Fix Versions
-------- ------- --------------- ------------
lightgbm 4.7.0   CVE-2026-92786
pillow   13.0.0  CVE-2026-137940
sqlparse 0.6.0   CVE-2026-112307 0.6.1

$ npm audit --audit-level=high                                     # Node 22, npm 10.9.9
parse5  7.0.0 - 8.1.0
Severity: high
parse5: denial of service through incorrect low-surrogate pairing - https://github.com/advisories/GHSA-wp8c-jm64-5g84
fix available via `npm audit fix`
1 high severity vulnerability
```

| Advisory | Package and pin | Where it is used | Patched release |
|---|---|---|---|
| CVE-2026-112307 (GHSA-xmww-55xg-h3vc) | sqlparse 0.6.0 | development lock, required by mlflow-skinny | 0.6.1 |
| GHSA-wp8c-jm64-5g84, high | parse5 8.0.1 | `package-lock.json`, required by jsdom for the dashboard test | 8.1.1 |
| CVE-2026-92786 (GHSA-fhjh-xqqj-cjf5), high | lightgbm 4.7.0 | both lock files | none: 4.7.0 is affected and is the newest release on PyPI |
| CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), moderate | pillow 13.0.0 | development lock, required by Matplotlib | none: 13.0.0 is affected and is the newest release on PyPI |

## Repairs

`sqlparse` was upgraded to 0.6.1 in a clean environment built from the development lock, and `scripts/lock_requirements.py` was run. The development lock changed in one line and still has 102 pins. The runtime lock did not change (30 pins).

`npm audit fix` changed seven lines of `package-lock.json`: parse5 8.0.1 to 8.1.1, and entities 8.1.0 to 9.0.0, which parse5 8.1.1 requires. `package.json` did not change.

## Exception

No upgrade or downgrade removes the LightGBM and Pillow findings.

CVE-2026-92786 needs a crafted LightGBM text model and a SHAP (feature contribution) prediction. `load_bundle` in `src/gridflex/model.py` loads one model, `models/production/model.txt`, and first checks its SHA-256 against the committed model card. No endpoint accepts a model file. Nothing in `src`, `scripts` or `tests` requests contributions.

CVE-2026-137940 needs an `ImageMath` divide or modulo on an untrusted image. Nothing in this repository imports Pillow or `ImageMath`. Pillow is installed for Matplotlib in the development environment and is not in the container image.

The audit step now passes `--ignore-vuln CVE-2026-92786 --ignore-vuln CVE-2026-137940`. Every other advisory still fails the step. The step also fails after 31 January 2027, so the exception cannot continue without a review.

At that review, or sooner if a patched release appears: lock the patched version with `scripts/lock_requirements.py`, remove its flag and re-run the checks. When both flags are gone, remove the date check. If no patched release exists, record a new dated decision by the owner before changing the date.

## Checks

Run in a second, fresh environment installed with `pip install -r requirements-dev.lock && pip install --no-deps -e .`, and with a fresh `npm ci --ignore-scripts`:

| Check | Result |
|---|---|
| `ruff check src tests scripts` | All checks passed |
| `ruff format --check src tests scripts` | 27 files already formatted |
| `pytest --cov=gridflex` | 62 passed, 85% coverage |
| The audit command with the two flags | No known vulnerabilities found, 2 ignored |
| The audit command without the flags | lightgbm 4.7.0 and pillow 13.0.0 only |
| `pip-audit -r requirements-runtime.lock --no-deps --disable-pip` | lightgbm 4.7.0 only |
| `npm audit --audit-level=high` | found 0 vulnerabilities |
| `npm run test:ui` against the service started from that environment | UI integration passed; 48 slots, replay mode |
| The date check with the clock set to 22 December 2026, 31 January 2027 and 1 February 2027 | passes, passes, fails with the lapse message |

Not run locally: the Docker build and Terraform validation. CI runs them on the pull request.
