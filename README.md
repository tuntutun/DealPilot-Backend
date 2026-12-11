# DealPilot — Backend

Split from DealPilot-Vision2 at `15189dc482cfae4dfe996208a9a0bbe2cc2d2dae`. The original repository retains the full history.

Repository: https://github.com/tuntutun/DealPilot-Backend

Development and delivery branch: `test`. Publish and verify this organization branch before deploying to the test phone.

The backend owns the Android app (accessibility, screenshots, input, OCR, overlay), the DealPilot server that runs the Python kernel for each phone (`server/`, see `server/README.md`), state and the APK build. From 0.6.0 the kernel and the model key are on the server only; the APK carries no Python and no model key. UI and algorithm sources are imported from the other two repositories at exact commits in `repositories.lock.json`. Generated dependency trees are ignored by Git.

Place all three repositories beside each other, then run:

```sh
python3 tools/prepare_dependencies.py
sh tools/build.sh :app:assembleDebug :app:testDebugUnitTest :app:lintDebug
```

Use `python3 tools/prepare_dependencies.py --clone` to fetch missing dependency repositories at the pinned commits. Existing local repositories are read through Git objects, without copying uncommitted files. Do not edit materialized dependency files. Update source repositories first, merge their changes into `test`, and update the lock file in a backend feature branch. Merge backend changes into `test` before deployment.

For private component repositories, configure the backend Actions secret `COMPONENTS_READ_TOKEN` with read-only contents access to the frontend and algorithm repositories. It is used only for Git transport and is not stored in the APK or lock file. Local sibling checkouts do not require a token.

Test APKs are signed with one fixed key so each build installs over the previous one and the phone keeps its saved server connection. CI reads it from the Actions secrets `DEALPILOT_SIGNING_KEYSTORE_BASE64` (base64 PKCS12 keystore, alias `dealpilot-test`) and `DEALPILOT_SIGNING_PASSWORD`, refuses to build without them, and checks both APKs against the certificate digest in `tools/test-signing-cert.sha256`. For a local build that must install over CI builds, export `DEALPILOT_SIGNING_STORE_FILE` and `DEALPILOT_SIGNING_PASSWORD` before `tools/build.sh`. Without them a local build uses the machine's debug key and cannot replace a CI build on the phone. The keystore is never committed.
