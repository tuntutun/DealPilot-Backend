# Drawer and cart repair, 0.5.44

The 0.5.43 incident task `3a0f01fa-b564-4cda-af69-312cdc13d1ae` failed before a verified cart quote existed. Its first offer image was captured before the first scroll. Five saved images show the same coupon area while the product backdrop changes. Background scrolling is one demonstrated defect, not an explanation for every error.

Independent failures in the saved evidence:

- The accessibility tree described the underlying product, including a subsidy absent from the drawer image.
- Model coupon rectangles did not describe the original 1280 × 2772 image. Independent OCR also misspelled one coupon name. A standalone `¥5` fragment did not receive a discount role, although the threshold was read as 5.01 yuan.
- Three nonempty offer answers were labeled PRODUCT_DETAIL and discarded by a page-label gate.
- Add attempts were not sent and returned the same generic selection-surface error. Cart entry was subsequently sent, but all three image captures were rejected before Android's screenshot API. The old diagnostics do not establish which capture predicate failed; they do not establish platform privacy blocking.

## Implemented behavior

The host now binds an opaque drawer to its saved image, independently observed close control and content rectangle. Drawer gestures carry no underlying scroll-node target. The scan opens supported read-only expansions, checks only the viewer for progress, detects backdrop movement separately, and does not search by scrolling the product detail. Missing geometry remains a coverage gap.

Offer facts keep separate integer-fen amounts, thresholds, conditions, state, source fragments and evidence references. A wrong model rectangle can be rebound only to one independent OCR region. Coupon-name spelling tolerance does not apply to numbers or eligibility markers. A conditional member coupon is not reported as already deducted. Valid visible facts survive an incorrect PRODUCT_DETAIL label; unresolved candidates and missing fields remain available for one bounded reread of the original image. Detail display prices remain separate from verified cart totals.

After the user selects a SKU and presses Next, semantic comparison still occurs in the cart. Android capture diagnostics now identify each rejecting predicate and retain its window inventory. Snapshot roots and inventories use one window list. Opaque cart events can initiate a read without requiring text nodes first.

For opaque carts, a model row rectangle must agree with independent OCR title, configuration and quantity evidence. A target checkbox requires a small gutter checkbox image, a unique target row and a verified selection. Automatic visual selection currently requires zero selected rows; a mixed selected scope is never quoted as one item. Before dispatch Android compares the current row and footer pixels against the saved image. After selection the host forces a new capture and reads the resulting total. Missing facts permit bounded cart-only rereads, never another add.

All model field requirements and workflow constraints are in the algorithm JSON contract and closed schemas. No new behavioral prompt instructions are used.

## Upstream reuse assessment

No source code from the following projects was copied or installed as a runtime dependency.

| Source revision | Applied here | Not imported |
| --- | --- | --- |
| [PriceLens 79e8bbc](https://github.com/wuliao00/PriceLens/tree/79e8bbc4c1a20a59c8da667cb8ba0cd2ab6c95a8) | Spatial grouping of adjacent OCR fragments and separation of monetary roles, sources and uncertainty | Its entire Android pipeline and probabilistic price confidence |
| [ValuSee 9b2c0ee](https://github.com/biheto/ValuSee/tree/9b2c0eec252de83037054333570a4d5553ca1002) | Explicit missing-information records and evidence-linked supplementary reads | Price calculations that can substitute zero for missing prices or deduct gift value from cash |
| [Q-calculator ccece53](https://github.com/CyrilFeng/Q-calculator/tree/ccece53668d33dfaef4afd28392ed9c29a1f2e27) | Clear separation of rule-derived estimates and observed totals, retained in the contract | Spring calculation/permutation engine; incomplete coupon conditions do not authorize calculated purchase plans |
| [McD-saver 11ae69f](https://github.com/yuxinlaile/McD-saver/tree/11ae69f50c58156f30a228ce549e5e5fe3304729) | Candidate-versus-observation separation informed the review | McDonald's endpoints, floating-price conversion heuristics and missing-price defaults |
| [OpenCoupon 54a2659](https://github.com/EvgeniiKlepilin/open-coupon/tree/54a2659e2c1bf7b85f3f27f4a49acaab34aa3222) | Before/after evidence and a mandatory fresh quote after changing selection | Browser DOM observer, coupon trials and coupon restoration. Any later trial flow must reset its baseline and reprice after restoration |

## Validation boundaries

The fixture `tests/fixtures/offer-incident-043.json` preserves the original model answers and OCR records, including their errors. Regression checks cover coordinate rebinding, 5 yuan versus a 5.01 yuan threshold, incorrect units, conflicting conditions, ambiguous regions, drawer-only fingerprints, read-only expansions, split cart totals and opaque cart selection followed by a new capture.

Unit tests, Android compilation/lint, remote publication, artifact installation, and a real shopping run are distinct checks. Delivery records beside the APK must report the final component commits and device result. This document does not claim that installation proves a successful shopping flow.
