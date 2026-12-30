"""The source privacy check and the panel's reserved-value check both stay strict."""
import json

import pytest

from firmware.front_panel.service.panel_actions import Rack


@pytest.mark.parametrize('first,allowed', [(0,False), (1,True), (254,True), (255,False)])
def test_reject_reserved_rack_values_even_in_fleet(tmp_path, first, allowed):
    cells = ([first]*4, [1,2,3,4])
    rack = Rack(lambda _: dict(result='status', enabled=True, busy=False, faulted=False, loaded=1,
                               active=2, cur=-1, target=None))
    rack.config, rack.fleet = tmp_path/'rack', tmp_path/'fleet'
    names = [':'.join(f'{n:02X}' for n in entry) for entry in cells]
    rack.config.write_text('ascent_picker_rt v1\n' + ''.join(f'cell {s} Item\n' for s in names))
    rack.fleet.write_text(json.dumps({f'bb_mac_addr_{i}': [hex(k) for k in entry]
                                     for i,entry in enumerate(cells)}))
    if allowed:
        assert len(rack.rows()) == 2
    else:
        with pytest.raises(ValueError, match='Rack changed'):
            rack.rows()
