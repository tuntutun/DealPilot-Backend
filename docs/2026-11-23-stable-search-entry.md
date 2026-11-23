# Stable home search entry, 0.5.47

0.5.46 corrected the JD page to HOME, but native checks refused all three OPEN_SEARCH attempts as guided_page_changed (events 229937, 229942, 229947). No click was sent. The observed header changed its rotating hint from 灯芯绒西装 to mac bookpro m5 to 苹果手机18, while the named search container retained its resource ID, class and bounds. Category controls also moved slightly. The old guard compared every top-of-screen node, including rotating suggestions and unrelated feed containers.

The additional OPEN_SEARCH path now rebinds one unchanged wide named search entry against both snapshots and requires global home navigation in both. It verifies package, window, dimensions, enabled/clickable state, label, resource, class and rectangle. It rejects local/shop search, editable fields, moved/disabled controls, changed windows and missing home navigation. This exception cannot authorize typing or submitting. Existing ownership, foreground, protected-page, point-obstruction and commerce checks remain in force.

Explicit retry can start a fresh bounded attempt batch only for an action proven not sent, with a new request identity. Sent or uncertain inputs are still retained. Failure text now distinguishes an identified entry whose click was refused from an actual dispatched click.

Tests replay the real native home tree with changing hints and moving category controls, and reject changed controls/scopes/windows. The on-device delivery record remains failed for 0.5.46 until the next published build proves the complete search sequence.
