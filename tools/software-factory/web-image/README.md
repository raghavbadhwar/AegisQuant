# Trusted verification image for the analyst desk

Use this optional profile for C13 after committing a real desk entry point at `apps/desk/src/main.tsx`. It runs candidate TypeScript in disposable network-isolated containers. The quick gate type-checks the source and tests and runs Vitest. The complete gate also builds the production bundle and runs headless Chromium, with an image-owned offline smoke check and the desk's Playwright journeys. Each gate starts in a fresh container, with a single read-only mount containing only allowed desk sources and tests. Use a local Docker engine on macOS or Linux.

## Provision once on a trusted machine

Run these steps in this directory. Building the image requires access to Microsoft's public base image and the npm registry. The factory never pulls an image or resolves npm dependencies while verifying a candidate.

1. Use the Playwright base image matching the exact `@playwright/test` version in `package.json`. Pull it once and record its platform-specific image ID and the immutable repository digest. Use the returned repository digest as the Docker build argument.
2. If a reviewed `package-lock.json` is not present, run `npm install --package-lock-only --ignore-scripts --no-audit --no-fund` against the image-owned manifest. Review and retain the lockfile and its checksum. It pins the full dependency graph. Repeat this step only for a deliberate dependency upgrade.
3. Build the image and retain the full local image ID with the lockfile hash and source revision. The factory requires the full `sha256:…` local image ID. Put image changes through ordinary operator review.

```bash
docker pull mcr.microsoft.com/playwright:v1.64.1-noble
docker image inspect --format '{{index .RepoDigests 0}}' mcr.microsoft.com/playwright:v1.64.1-noble
docker build --build-arg BASE_IMAGE='mcr.microsoft.com/playwright@sha256:<digest from inspect>' -t aegis-desk-checks:local .
docker image inspect --format '{{.Id}}' aegis-desk-checks:local
```

The Playwright base supplies browser binaries; the reviewed package lock supplies React, TypeScript, Vite, Vitest and the matching Playwright runner. If the toolchain changes, build a new image, re-run acceptance on a trusted baseline and pin the new ID in a new factory run. Do not bind a Docker socket, credentials, host node_modules or a home directory into the verifier.

## Source and test contract

- Source additions or changes live under `apps/desk/src/` as regular `.ts`, `.tsx` or `.css` files. Keep the bootstrap in `src/main.tsx`. Vite uses the verifier's static index document with a `div#root`. A pilot that needs other static asset types requires a reviewed change to the snapshot contract.
- The test author can add new `apps/desk/tests/**/*.test.ts(x)` for Vitest and `*.spec.ts(x)` for Playwright. Tests already in the target revision remain protected from task output. Required test suites must contain at least one test. The trusted browser smoke verifies an offline-safe main landmark with the API unavailable. The desk journeys should additionally mock deterministic API fixtures and assert that an analyst can see a filing change, open evidence and save a reviewed result.
- Candidate package scripts and Vite, TypeScript, Vitest and Playwright configuration files are excluded. Financial calculations remain server-owned. Test shared types as a copied or generated checked-in file inside the approved source folder.
- The worker user's temporary files, limited to 512 MiB, disappear with the container. Each profile invocation has a total wall-clock budget. Candidate code can run only within the container during these gates. A successful test run by itself does not establish correctness or adversarial trustworthiness of candidate-authored tests; the independent acceptance, human review and product gates still apply.
- The portable tests inspect role ownership, staged inputs, subprocess arguments and isolation flags without Docker. An actual green desk release also requires the pinned image, supported host and real desk sources. Published browser screenshots and traces require a separately designed, bounded artifact export.

[Playwright Docker images](https://playwright.dev/docs/docker) · [Docker run isolation options](https://docs.docker.com/reference/cli/docker/container/run/) · [Vitest](https://vitest.dev/guide/) · [Vite](https://vite.dev/guide/)

## Verification recorded during setup

The included lock resolved 103 integrity-pinned packages. On a synthetic React fixture, the runner passed strict TypeScript 5.9.3, Vitest 4.0.18 and a production Vite 7.3.1 build inside fresh Linux filesystem sandboxes. Playwright 1.64.1 enumerated both the image-owned smoke test and an independent desk journey. This host had no Docker engine or usable browser binary. The pinned Chromium download returned HTTP 403; browser execution and the complete Docker profile still need a supported host. None of these checks establishes that the proposed analyst desk itself is implemented.
