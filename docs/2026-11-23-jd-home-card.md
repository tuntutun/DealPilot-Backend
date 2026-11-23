# JD home card misclassified as a selected SKU, 0.5.46

On-device event 229805 from task `07b09190-37c7-4586-953d-3cefa74312b7` proves that the search bar was present in the accessibility tree (n98/n99, named 搜索栏), while guided_pages returned SKU_PANEL. The raw selectedSkuAdd pointed to n83, a 123 px wide recommendation-card add icon at [1130,2368,1253,2489] on a 1280x2772 home page. The tree was not truncated and contained no obstructing accessibility overlay. Thus missing search labels and node truncation were not the primary cause in this observed run.

SelectedSkuCart previously accepted a unique add-labelled control anywhere in the lower 52 percent of the screen, without requiring a footer-sized button. The home feed happened to contain exactly one such icon. The page classifier used that binding before checking HOME, preventing OPEN_SEARCH from ever being proposed.

Native add binding and the Python reader now require a bottom submit-sized control (center below 75 percent, width at least 25 percent). This is control identification only: SKU text and quantity remain optional before add and are verified in the cart. The image-bound SKU path already requires specification headings and a bottom add caption and is unchanged.

The original native tree, trimmed to relevant home and add controls, is retained as a fixture. Tests assert HOME classification and the exact live search target/point, run the full search flow with that fixture, reject recommendation-card add icons, and preserve an actual footer with unreadable SKU values.

0.5.45 successfully restored JD from the workbench and removed its own overlay during observation, but did not complete search. Its delivery report is marked failed_on_device. 0.5.46 requires a new published build and device run before claiming resolution.
