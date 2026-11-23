# Search and window follow-up, 0.5.45

The 0.5.44 on-device run did not complete. Taobao task `d19203e8-e9a4-4009-a458-9d9604991613` saved the selected-SKU image, but event 228192 refused the add before dispatch: `capture_window_obscured`. Window 249 was a large accessibility overlay. Its dimensions matched the expanded progress panel, but the previous diagnostic omitted non-application window owners, so ownership is not proven retrospectively.

The new path removes its progress window, waits up to 900 ms for its disappearance, and clears the accessibility cache on API 33+. It never exempts an overlay still reported by Android. Text reads now use the same suppression lifecycle. Window owners, removed-window ID and attached/suppressed state are recorded. See the [Android cache API](https://developer.android.com/reference/android/accessibilityservice/AccessibilityService#clearCache()).

JD task `07b09190-37c7-4586-953d-3cefa74312b7` launched/resumed the app but issued no OPEN_SEARCH. The device screenshot showed the global home search bar. The Android view hierarchy identified SearchBoxDynamic with obfuscated resource `a8h`, a rotating product hint, and a child search button. Existing navigation recognized fixed search captions or resource IDs containing search. The old run did not retain its accessibility tree; the exact failed classification remains to be confirmed with the new diagnostics.

The mobile adapter binds the unique wide home search widget, or the ancestor of its search button, only with bottom navigation evidence. It rejects local/shop scope, editable input, and ambiguous bars. All taps remain bound to the current Android control and retain the existing point/commerce guards. Search logs now distinguish entry, input, submit and results checkpoints and preserve the native search observation.

A separate resume defect was confirmed from the persisted JD task: RESUME_SHOP was retained as a one-time dispatch, so subsequent retries from the workbench did not reopen the shop. Returning to the existing app now receives a fresh per-resume request, while the search-input and submission ledger remains unchanged.

Validation: 266 Python checks passed, including the dynamic JD home-to-results flow, missing-scope and ambiguous-control cases. Android build and lint passed; the additional window regression confirms a hidden flag never bypasses a still-present overlay. Real-device outcome must be recorded after installing the published build. Frontend and algorithm pins are unchanged. No extra prompt rules were added.
