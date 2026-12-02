"""Offline widget consumer for the ASCENT runtime capability document."""

SCHEMA = 'ascent.widget.runtime-capabilities.v1'
OPERATION = 'wifi.client.scan'


def scan_control(reply, *, request_generation, current_generation, receiver, boot):
    """Return whether the widget should offer Scan and its display reason."""
    if request_generation != current_generation:
        return False, 'selection_changed'
    if not isinstance(reply, dict) or reply.get('schema') != SCHEMA:
        return False, 'status_unavailable'
    session = reply.get('receiver_session')
    if not receiver or not boot or not isinstance(session, dict) or not session.get('boot_id'):
        return False, 'receiver_session_unverified'
    if (session.get('receiver_id'), session.get('boot_id')) != (receiver, boot):
        return False, 'receiver_session_changed'
    operations = reply.get('operations')
    scan = operations.get(OPERATION) if isinstance(operations, dict) else None
    if not isinstance(scan, dict):
        return False, 'host_binding_unavailable'
    if scan.get('available') is True:
        return True, None
    reason = scan.get('reason')
    return False, reason if isinstance(reason, str) and reason else 'status_unavailable'


def main():
    # Synthetic read-only host response. The example makes no HTTP requests.
    reply = {
        'schema': SCHEMA,
        'receiver_session': {
            'receiver_id': 'demo-a', 'boot_id': 'boot-1', 'observed_at_unix_ms': 1000,
        },
        'operations': {OPERATION: {'available': True, 'reason': None}},
    }
    missing_binding = {**reply, 'operations': {}}
    unverified_boot = {**reply, 'receiver_session': {'receiver_id': 'demo-a'}}
    cases = (
        ('Current receiver', reply, 1, 'demo-a', 'boot-1', (True, None)),
        ('Late reply', reply, 2, 'demo-a', 'boot-1', (False, 'selection_changed')),
        ('Receiver swap', reply, 1, 'demo-b', 'boot-1', (False, 'receiver_session_changed')),
        ('Receiver reboot', reply, 1, 'demo-a', 'boot-2', (False, 'receiver_session_changed')),
        ('Missing binding', missing_binding, 1, 'demo-a', 'boot-1', (False, 'host_binding_unavailable')),
        ('Unverified boot', unverified_boot, 1, 'demo-a', 'boot-1', (False, 'receiver_session_unverified')),
    )
    for label, record, generation, receiver, boot, expected in cases:
        result = scan_control(record, request_generation=1, current_generation=generation,
                              receiver=receiver, boot=boot)
        if result != expected:
            raise AssertionError((label, result, expected))
        available, reason = result
        print(f'{label}: ' + ('show Scan' if available else f'hide Scan ({reason})'))


if __name__ == '__main__':
    main()
