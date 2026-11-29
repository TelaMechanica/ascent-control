# Desktop UI typography

ASCENT Control uses three local font families. Segoe UI is used for readable interface text, Bahnschrift for structural headings and navigation, and Cascadia Mono for exact technical values. The stylesheet lists local fallbacks. AC and AC+ use the same roles in the desktop renderer.

| Role | Size at default browser scale | Weight |
| --- | ---: | ---: |
| Prose, form text, and table cells | 14 px | 400 |
| Field labels, table headings, and controls | 13 px | 600 |
| Status values and emphasized table values | 14 px | 600 |
| Section headings | 15 px | 700 |
| Device title | 18 px | 700 |
| Primary navigation | 13 px | 700 |
| Captions and hints | 12 px | 400 |
| Technical values, firmware versions, frequencies, and logs | 13 px | 400 |
| Prominent numeric readouts | 16 px | 700 |

Use the shared `--type-*` roles in `runtime/www/app.css`. Sizes are defined relative to the document root. Keep exact identifiers and units in their original case. Use uppercase for the approved navigation names, sentence case for explanatory copy, and concise status labels without a trailing period. Established uppercase control labels can stay where they identify an existing action. Give the status text semantic color in both Day and Night themes.

## Changes in this pass

- Moved prose, labels, buttons, forms, tables, RF band values, dialogs, and diagnostic output onto shared text roles. The public stylesheet went from 38 numeric font overrides outside the role definitions to two icon sizes.
- Removed decorative rail numbering and panel-heading punctuation. Standardized positive, warning, and error colors through theme tokens.
- Rewrote 16 public UI messages in sentence case across RF, firmware, RC, Live, the layout editor, and diagnostics. Preserved operational warnings, status meanings, and control behavior.
- Aligned native startup and video-window typography with the web interface. These two native views take effect when the desktop executable is rebuilt.

Validation covers computed typography in Edge for representative panels, controls, key/value rows, tables, RF data, and Day/Night status color. The desktop render checks exercise edition branding, navigation, connected and disconnected states, and Widget Manager. Separately distributed widgets own the typography of their standalone interfaces.
