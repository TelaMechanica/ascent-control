"""Project bound widget lifecycle and bridge observations into layout candidates.

This module does not inspect a package, contact a receiver, or authorize writes.
Callers must obtain both observations under the same selected-receiver binding and
must revalidate the binding, boot, runtime state and capabilities at dispatch.
"""

from subprocess import TimeoutExpired

from .service_access import AccessDenied
from .service_credentials import CredentialError

_SCHEMA = 'ascent.widget.lifecycle.v1'

# Only first-party executors reviewed by the host are admitted here. Package
# metadata alone cannot add an executor or grant a receiver capability.
_WIDGETS = {
    'mapster': {'target': 'map-main', 'actions': {
        'move': 'supports_widget_position',
        'resize': 'supports_widget_resize',
        'opacity': 'supports_opacity',
    }},
    'picker': {'target': 'picker', 'actions': {
        'move': 'supports_widget_position',
        'resize': 'supports_widget_resize',
    }},
}


def observe_layout_lifecycle(*, capture, read_session, observe_mapster, observe_picker):
    """Independently observe widget states between two selected-boot checks.

    Callbacks are host-owned receiver adapters, not package-provided code.
    ``capture`` returns (binding, receiver), ``read_session`` takes receiver
    and returns (binding, session), and each widget probe takes receiver and
    boot_id and returns a receiver_state string. Expected per-widget failures
    leave that widget unknown; a selection or boot change invalidates the whole
    observation. This never infers running state from package presence.
    """
    binding, receiver = capture()
    first_binding, first = read_session(receiver)
    if (first_binding != binding or not isinstance(receiver, dict)
            or not isinstance(first, dict) or not receiver.get('device_id')
            or first.get('receiver_id') != receiver['device_id']
            or not isinstance(first.get('boot_id'), str) or not first['boot_id']):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    widgets = {}
    for widget_id, observe in (('mapster', observe_mapster), ('picker', observe_picker)):
        try:
            state = observe(receiver, first['boot_id'])
        except AccessDenied as exc:
            if str(exc) in ('RECEIVER_BINDING_CHANGED', 'WIDGET_BOOT_CHANGED',
                            'RECEIVER_ENROLLMENT_CHANGED'):
                raise
            state = 'unknown'
        except (CredentialError, OSError, TimeoutExpired):
            state = 'unknown'
        if state not in ('running', 'absent', 'runtime_unavailable'):
            state = 'unknown'
        widgets[widget_id] = {'receiver_state': state}
    last_binding, last = read_session(receiver)
    final_binding, final_receiver = capture()
    if (last_binding != binding or final_binding != binding or final_receiver != receiver
            or not isinstance(last, dict) or last.get('receiver_id') != receiver['device_id']):
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    if last.get('boot_id') != first['boot_id']:
        raise AccessDenied('WIDGET_BOOT_CHANGED')
    return {'schema': _SCHEMA, 'receiver': dict(receiver),
            'receiver_session': dict(last), 'widgets': widgets}


def discover_layout(service, *, library, classic_library, picker_library=None):
    """Read each widget independently and project current bridge capabilities."""
    def picker(receiver, boot):
        if receiver['device_name'] == 'Ascent_VRX':
            item = service.picker_classic_inventory(reviewed_target=receiver, boot_id=boot,
                                                    library=picker_library if picker_library is not None else library)
        else:
            item = service.picker_max_inventory(reviewed_target=receiver)
        state = item.get('state') if isinstance(item, dict) else None
        return {'Loaded': 'running', 'Absent': 'absent',
                'Runtime unavailable': 'runtime_unavailable'}.get(state, 'unknown')

    def mapster(receiver, _boot):
        binding = service.capture_mapster_view()
        if binding[1] != receiver:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if receiver['device_name'] == 'Ascent_VRX':
            item = service.mapster_classic_inventory(reviewed_target=binding, library=classic_library)
            if not isinstance(item, dict) or item.get('ok') is not True:
                return 'unknown'
            if item.get('state') in ('unloaded', 'stock_absent', 'stock_unloaded'):
                return 'absent'
            if item.get('state') not in ('loaded', 'stock_loaded'):
                return 'unknown'
            if item.get('runtime_active') is not True:
                return 'runtime_unavailable'
            service.mapster_renderer_status(reviewed_target=binding)
            return 'running'
        item = service.mapster_max_widget(reviewed_target=receiver, library=library, action='status')
        if not isinstance(item, dict) or item.get('ok') is not True:
            return 'unknown'
        if item.get('files_present') is False:
            return 'absent'
        if item.get('files_present') is not True or item.get('installed_version') != '1.2.2':
            return 'unknown'
        return 'running' if service.mapster_max_runtime_verified(reviewed_target=binding) else 'runtime_unavailable'

    lifecycle = observe_layout_lifecycle(
        capture=service.capture_mapster_view,
        read_session=lambda receiver: service.widget_manager_session(reviewed_target=receiver),
        observe_mapster=mapster, observe_picker=picker)
    receiver = lifecycle['receiver']
    boot_id = lifecycle['receiver_session']['boot_id']
    binding = service.capture_mapster_view()
    if binding[1] != receiver:
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    try:
        bridge = service.layout_bridge_capabilities(reviewed_target=binding)
    except AccessDenied as exc:
        if str(exc) in ('RECEIVER_BINDING_CHANGED', 'WIDGET_BOOT_CHANGED',
                        'RECEIVER_ENROLLMENT_CHANGED'):
            raise
        bridge = None
    except (CredentialError, OSError, TimeoutExpired):
        bridge = None
    last_binding, last = service.widget_manager_session(reviewed_target=receiver)
    if last_binding != binding[0] or not isinstance(last, dict) or last.get('receiver_id') != receiver['device_id']:
        raise AccessDenied('RECEIVER_BINDING_CHANGED')
    if last.get('boot_id') != boot_id:
        raise AccessDenied('WIDGET_BOOT_CHANGED')
    return project_layout_widgets(lifecycle, bridge, receiver=receiver, boot_id=boot_id,
                                  bridge_receiver=receiver, bridge_boot_id=boot_id)


def project_layout_widgets(lifecycle, bridge, *, receiver, boot_id,
                           bridge_receiver=None, bridge_boot_id=None):
    """Return action availability for one current, boot-bound lifecycle snapshot.

    ``bridge`` is the full get_capabilities response, or None when unavailable.
    A bridge reply must be accompanied by the independently captured receiver and
    boot of that observation. Different or incomplete bindings are refused.
    """
    if (not isinstance(lifecycle, dict) or lifecycle.get('schema') != _SCHEMA
            or not isinstance(receiver, dict) or not receiver.get('device_id')
            or lifecycle.get('receiver') != receiver
            or not isinstance(boot_id, str) or not boot_id):
        raise ValueError('LAYOUT_LIFECYCLE_BINDING_INVALID')
    session = lifecycle.get('receiver_session')
    if (not isinstance(session, dict) or session.get('receiver_id') != receiver['device_id']
            or session.get('boot_id') != boot_id):
        raise ValueError('LAYOUT_LIFECYCLE_BINDING_INVALID')
    widgets = lifecycle.get('widgets')
    if not isinstance(widgets, dict):
        raise ValueError('LAYOUT_LIFECYCLE_INVALID')
    if bridge is not None:
        if bridge_receiver != receiver or bridge_boot_id != boot_id:
            raise ValueError('LAYOUT_BRIDGE_BINDING_CHANGED')
        if not isinstance(bridge, dict) or bridge.get('ok') is not True or bridge.get('cmd') != 'get_capabilities':
            raise ValueError('LAYOUT_BRIDGE_OBSERVATION_INVALID')
    targets = bridge.get('widget_geometry_targets') if bridge is not None else None
    if (not isinstance(targets, list) or any(not isinstance(v, str) for v in targets)
            or len(set(targets)) != len(targets)):
        targets = None

    result = []
    for widget_id, spec in _WIDGETS.items():
        observed = widgets.get(widget_id)
        state = observed.get('receiver_state') if isinstance(observed, dict) else None
        state = state if state in ('running', 'absent', 'runtime_unavailable') else 'unknown'
        actions = {}
        for action, flag in spec['actions'].items():
            advertised = bridge.get(flag) if bridge is not None else None
            if state == 'unknown':
                availability = 'unknown'
            elif state != 'running':
                availability = 'widget_not_running'
            elif not isinstance(advertised, bool):
                availability = 'unknown'
            elif not advertised:
                availability = 'not_advertised'
            elif action in ('move', 'resize') and targets is None:
                availability = 'unknown'
            elif action in ('move', 'resize') and spec['target'] not in targets:
                availability = 'not_advertised'
            else:
                availability = 'available'
            actions[action] = {'state': availability, 'available': availability == 'available'}
        result.append({'id': widget_id, 'target': spec['target'],
                       'receiver_state': state, 'actions': actions})
    return {'schema': 'ascent.widget.layout-discovery.v1', 'receiver': dict(receiver),
            'boot_id': boot_id, 'widgets': result}
