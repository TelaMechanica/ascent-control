# Desktop UI typography

AC and AC+ use the typography from the desktop build preceding the November 29 font change. The shared stylesheet keeps the existing compact industrial type and layout. Native startup and video surfaces use their previous typography.

The November 29 change to larger proportional fonts was reverted after operator review. The sentence-case copy corrections remain. Future typography edits should preserve the established type and use side-by-side screenshots of the actual desktop pages before publication.

## Control consistency

The font declarations and native window styles are unchanged. Service Mode buttons use the existing primary and secondary control styles, and control rows wrap with the existing toolbar spacing. Dropdowns that previously used browser defaults now use the app's existing surface, border, and text colors while inheriting the surrounding font. Before-and-after Edge renders from both editions verified that the panel headings and prose kept their established typography.

## Page-by-page review

The review walked Device Info, RF, Hub, RC, Fleet, Firmware, Repeater, Widget Layout, Application Settings, Diagnostics, VTX Recovery and Live using disconnected, loading, connected, Advanced and error fixtures. The Widget Manager has a separate DOM render suite for discovery, import, load, unload and navigation. Representative page renders were inspected in Edge for both editions. The fixtures cover renderer behavior and do not exercise real device operations, every model-specific branch or third-party widget pages.

Advanced Live now handles an unreported endpoint, and failed Live reads show an error instead of a loading or generic eligibility message. Repeater distinguishes the first read from failure. Normal Manage RF keeps the per-band editor and local band plans, with board details and raw diagnostics under Advanced. The existing desktop font declarations are unchanged.
