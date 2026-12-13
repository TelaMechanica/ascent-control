from unittest.mock import Mock
import pytest
from runtime.panel_mapster import Tilesets


@pytest.mark.parametrize("entry,advance,back", [
    ("up", "right", "down"), ("down", "right", "up"),
    ("left", "down", "right"), ("right", "down", "left")])
def test_mapster_field(entry, advance, back):
    service = Mock()
    target = {"device_id": "A"}
    rows = [dict(id="0", selectable=False), dict(id="1", token="old", selectable=True),
            dict(id="3", token="revision", name="West", selectable=True)]
    service.map_storage_document.return_value = dict(
        catalog_expected_target=target, catalog=dict(catalog_schema=1, maps=rows))
    menu = Tilesets(service)
    assert menu.open(entry) == ["2  Stored map", "4  West"]
    assert menu.press(advance) == 1
    assert menu.press(back) == "closed"
    assert menu.press("center") == "unavailable"
    service.map_select_stored.assert_not_called()
    menu.open(entry)
    menu.press(advance)
    rows[-1]["token"] = "replacement"
    target["device_id"] = "B"
    service.map_select_stored.side_effect = ValueError("DEVICE_CHANGED")
    with pytest.raises(ValueError, match="DEVICE_CHANGED"):
        menu.press("center")
    assert menu.press("center") == "unavailable"
    service.map_select_stored.assert_called_once_with(
        dict(expected_target={"device_id": "A"}, id="3", token="revision"))
    service.map_select_stored.side_effect = None
    service.map_select_stored.return_value = {"running": True}
    menu.open(entry)
    assert menu.press("center") == {"running": True}
