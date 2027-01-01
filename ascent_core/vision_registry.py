"""Closed host build input for reviewed receiver visual widgets.

The public edition has no native visual worker enabled. The release builder
emits this data module and its paired catalog in a new, separate build tree.
No runtime path, user setting or downloaded package may extend these pins.
"""
FAMILIES = ()
RELEASES = ()
CATALOG_SHA256 = None
SERVICE_SHA256 = None
