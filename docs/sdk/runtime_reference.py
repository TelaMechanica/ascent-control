"""Offline widget consumer for the ASCENT runtime capability document."""

import argparse
from html import escape
from pathlib import Path

SCHEMA = 'ascent.widget.runtime-capabilities.v1'
HARDWARE_SCHEMA = 'ascent.receiver-hardware.v1'
OPERATION = 'wifi.client.scan'


def _session_problem(reply, request_generation, current_generation, receiver, boot):
    if request_generation != current_generation:
        return 'selection_changed'
    if not isinstance(reply, dict) or reply.get('schema') != SCHEMA:
        return 'status_unavailable'
    session = reply.get('receiver_session')
    if not receiver or not boot or not isinstance(session, dict) or not session.get('boot_id'):
        return 'receiver_session_unverified'
    if (session.get('receiver_id'), session.get('boot_id')) != (receiver, boot):
        return 'receiver_session_changed'
    return None


def receiver_profile(reply, *, request_generation, current_generation, receiver, boot):
    """Read model details for the current selection. Older hosts can omit them."""
    if _session_problem(reply, request_generation, current_generation, receiver, boot):
        return None
    profile = reply.get('receiver_profile')
    if not isinstance(profile, dict):
        return None
    status = profile.get('status')
    if status in ('unknown', 'ambiguous'):
        return {'status': status}
    if status not in ('matched', 'unqualified_firmware'):
        return None
    result = {'status': status}
    for key in ('family', 'definition_id', 'definition_revision'):
        value = profile.get(key)
        if not isinstance(value, str) or not value:
            return None
        result[key] = value
    if 'variant' in profile:
        variant = profile['variant']
        if variant is not None and (not isinstance(variant, str) or not variant):
            return None
        result['variant'] = variant
    algorithm = profile.get('service_client_key_type')
    if algorithm in ('ecdsa', 'ed25519'):
        result['service_client_key_type'] = algorithm
    return result


def receiver_hardware(reply, *, request_generation, current_generation, receiver, boot):
    """Return read-only facts matching the profile and the widget's current session."""
    profile = receiver_profile(reply, request_generation=request_generation,
                               current_generation=current_generation, receiver=receiver, boot=boot)
    if not profile or profile['status'] not in ('matched', 'unqualified_firmware'):
        return None
    inventory = reply.get('receiver_hardware')
    if not isinstance(inventory, dict) or inventory.get('schema') != HARDWARE_SCHEMA:
        return None
    for key in ('definition_id', 'definition_revision'):
        if inventory.get(key) != profile[key]:
            return None
    if not isinstance(inventory.get('facts'), list):
        return None
    facts = []
    required = ('kind', 'value', 'basis', 'evidence')
    for fact in inventory['facts']:
        if not isinstance(fact, dict) or not all(key in fact for key in required):
            return None
        fields = {key: fact[key] for key in (*required, 'firmware', 'board', 'role') if key in fact}
        if any(not isinstance(value, str) or not value for value in fields.values()):
            return None
        facts.append(fields)
    return {'schema': HARDWARE_SCHEMA, 'definition_id': profile['definition_id'],
            'definition_revision': profile['definition_revision'], 'facts': facts}


def scan_control(reply, *, request_generation, current_generation, receiver, boot):
    """Return whether the widget should offer Scan and its display reason."""
    problem = _session_problem(reply, request_generation, current_generation, receiver, boot)
    if problem:
        return False, problem
    operations = reply.get('operations')
    scan = operations.get(OPERATION) if isinstance(operations, dict) else None
    if not isinstance(scan, dict):
        return False, 'host_binding_unavailable'
    if scan.get('available') is True:
        return True, None
    reason = scan.get('reason')
    return False, reason if isinstance(reason, str) and reason else 'status_unavailable'


def fixture_results():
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
        yield label, *result


def write_demo(path, results):
    options = '\n'.join(
        f'<option data-available="{str(available).lower()}" data-reason="{escape(reason or "")}">'
        f'{escape(label)}</option>'
        for label, available, reason in results
    )
    with path.open('x', encoding='utf-8') as output:
        output.write(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ASCENT Widget Capability Demo</title>
  <style>
    body {{ font: 1rem system-ui, sans-serif; margin: 2rem auto; max-width: 44rem; padding: 0 1rem; }}
    select, button {{ font: inherit; padding: .35rem; }}
  </style>
</head>
<body>
  <h1>Widget Capability Demo</h1>
  <p>Choose a simulated host response to see when the widget offers Scan.</p>
  <label for="scenario">Host response</label>
  <select id="scenario">{options}</select>
  <button id="scan" type="button" hidden>Scan</button>
  <p id="status" role="status"></p>
  <script>
    const scenario = document.querySelector('#scenario');
    const scan = document.querySelector('#scan');
    const status = document.querySelector('#status');
    function render() {{
      const option = scenario.selectedOptions[0];
      scan.hidden = option.dataset.available !== 'true';
      status.textContent = scan.hidden ? option.dataset.reason : 'Scan available';
    }}
    scenario.addEventListener('change', render);
    scan.addEventListener('click', () => {{
      status.textContent = 'Simulated scan complete';
    }});
    render();
  </script>
</body>
</html>
""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--html', type=Path, help='write a local browser demo')
    args = parser.parse_args()
    results = list(fixture_results())
    for label, available, reason in results:
        print(f'{label}: ' + ('show Scan' if available else f'hide Scan ({reason})'))
    if args.html:
        write_demo(args.html, results)


if __name__ == '__main__':
    main()
