# Contributing to Insightarr

Use a fresh checkout and synthetic services. Review [the compatibility matrix](docs/compatibility.md) and [security guidance](SECURITY.md). Keep user-facing text and shared guides in English. Include the behavior, limitations, acceptance evidence and recovery steps with each change.

## Build and validate

1. On a development Docker host in the repository root, build a local candidate with `docker build -t insightarr:local .`. The two-stage build runs `npm ci` and `npm run build` inside the web build stage. To check the client independently use those two commands from `web/` with Node 26.
2. On the same host from the repository root, run backend tests in a network-disabled candidate with disposable storage.

   ```sh
   docker run --rm \
     --network none \
     --read-only \
     --tmpfs /tmp:rw,size=256m \
     --tmpfs /config:rw,uid=10001,gid=10001 \
     -v "$PWD/tests:/srv/tests:ro" \
     -w /srv insightarr:local \
     python -m unittest \
     discover -s tests -v
   ```

3. From the repository root, run `python3 tests/check_release.py` with Python 3.11 or later. This checks versions, routes, links and both Wiki formats offline.
4. On the same Docker host from the repository root, prepare the browser image and run the test matrix. Building requires network access to package registries. Tests create a fresh internal network and disposable volumes per suite and engine. No host ports are published.

   ```sh
   docker build -f tests/Playwright.Dockerfile \
     -t insightarr-browser:local .
   python3 tests/run_browser.py
   ```

   Use `--engine webkit` or `--engine chromium` to run a single engine. Optionally add `--previous insightarr:1.0.0` only if you already have that verified local image. The extra exercise cycles through upgrade, rollback and upgrade with a synthetic read grant. The baseline suites need only the current build.

5. To run the intercepted API smoke test from the repository root, use the built assets from step 1 (run the two Node commands in `web/` first).

   ```sh
   docker run --rm --network none \
     -v "$PWD/tests:/work/tests:ro" \
     -v "$PWD/web/dist:/work/web/dist:ro" \
     insightarr-browser:local node tests/browser_ci.cjs
   ```

## Review and handoff

Inspect the diff for credentials, identifying examples and generated data. Keep evidence anonymous. Record the platform image digest and the source revision. Use the [documentation guide](docs/documentation.md) to review the Wiki locally. Preserve the [MIT license](LICENSE) and [notices](THIRD_PARTY_NOTICES.md). Report sensitive issues [privately](SECURITY.md).
