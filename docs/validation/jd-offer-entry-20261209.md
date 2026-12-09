# JD offer entry regression, 2026-12-09

The recorded JD detail page exposed a short, clickable benefit row but no native
arrow node. Native and screenshot titles described the same product with different
OCR spelling. The offer scanner replaced the native title with that transcription
and stopped before dispatch. Its visual fallback also proposed `EXPAND_DETAILS`
on `PRODUCT_DETAIL`, which the executor rejects.

The fix retains the live native title when available, scopes image proposals to
the actions allowed on the current page, and explains rejected proposals in the
handoff. Current-frame visual titles remain a fallback when native titles are
absent. The shared title comparator and shopping actions are unchanged.

The recorded compact benefit strip now binds to its unique small native row via
an independently observed right chevron, two passive benefit labels supported by
OCR, and adjacent price/title geometry. It uses the existing native click,
fresh-page rebind, receipt handling, and post-open verification. It does not relax
the generic image guard to permit large clickable parents. The image fallback
also recognizes the OCR glyph `》` and requests exact observed target bounds.

## Evidence and limits

- `tests/fixtures/jd-compact-offer-20261209.json` retains all 70 saved native
  controls and OCR geometry. The delivery location is redacted. Native references
  were not saved in that model input, so tests assign IDs and do not infer parents.
- Compact-row replay runs `OfferScan.find`, re-read/rebind, `_guide_action` and
  `_guided_tap`. The Android receipt and following panel are simulated.
- Identity tests use the recorded native and visual title strings. A separate
  simulated image transition checks dispatch, verification, rejection reasons,
  budget exhaustion, and unknown receipts.
- No fixture or passing offline test is evidence of a successful device click.
  Installation and a live JD check occur only after this MR is merged and the
  remote `test` commit is verified.

## Integration

Based on Backend `a3c977e1156c5cb55f563ccf9742b840d6fcba33`, including the JD search
and cross-platform specification search changes. The existing lock matches both
other repositories' current `test` heads:

- Frontend: `945103d9be94380695d08d5f4b8b62895cf7772b`
- Algorithm: `25cdaad9642e5fd38501935ca71d0779a187a765`

No new product-switch interaction is introduced. Version: `0.5.102-jd-offer-entry`
(103).

## Validation commands

```sh
python -B tools/verify_kernel.py
python -B -m unittest discover -s tests -v
./gradlew :app:testDebugUnitTest :app:assembleDebug :app:lintDebug --offline --no-daemon --console=plain
git diff --check
```

The local Android run uses the prepared pinned dependencies, existing Android
SDK/JDK/Gradle caches, and Python 3.11. Test counts and final results are recorded
in the MR description.
