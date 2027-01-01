"""First-party receiver visual service. No desktop program from a package runs here."""
from hashlib import sha256
import re

from . import vision_registry, vision_widget
from .receiver_profiles import MAX_HF_NORMAL, MAX_WF_NORMAL, widget_dependency_plan
from .receiver_ssh import check_netrunner_boot_reply, netrunner_boot_guard, widget_session_command
from .service_access import AccessDenied


HOST = '/usrdata/ascent/runtime/vision-v1/visionctl'
HOST_SHA256 = vision_registry.SERVICE_SHA256
UPLOAD = ('install', 'update', 'rollback')
ACTIONS = (*UPLOAD, 'unload', 'recover', 'show', 'hide', 'selector', 'input')
DISPLAYS = ('ready', 'submitted', 'hidden')
_INPUT_FIRMWARE = 'Ascent_VRX_Max_19_2_17'
_FIRMWARE = ('Ascent_VRX_Max_19_2_14', _INPUT_FIRMWARE)
_STATUS = re.compile(
    r'vision-v1 ([a-z][a-z0-9-]{2,31}) (vrx\.max\.(?:wf|hf)) (absent|running|runtime_unavailable|interrupted) '
    r'([0-9a-f]{64}|-) ([0-9a-f]{64}|-) (missing|ready|submitted|hidden) '
    r'(waiting|paused|unsupported|stale|searching|offset|centered|partial|-) '
    r'(0|[1-9][0-9]{0,19}) (0|[1-9][0-9]{0,19})'
    r'(?: aux-v1 (?:(invalid)|(0|[1-9][0-9]{0,9}) (0|[1-9][0-9]?) (0|[1-9][0-9]{2,3})))?\n')


def profile(receiver):
    name, hardware = receiver.get('device_name'), receiver.get('hardware')
    serial, firmware = receiver.get('serial_number'), receiver.get('firmware')
    if (not isinstance(serial, str) or not serial.strip() or not isinstance(name, str)
            or not name.isascii() or firmware not in _FIRMWARE):
        return None
    for model, board in (MAX_WF_NORMAL, MAX_HF_NORMAL):
        if (name.lower(), hardware) == (model.lower(), board):
            return (widget_dependency_plan(model, hardware, firmware) or {}).get('definition_id')
    return None


def registered(widget):
    """Both the installed adapter and the authenticated catalog must agree."""
    from . import tracker_bench
    rows = tracker_bench._catalog_rows(tracker_bench.manager_catalog())
    return {r.version: r for r in vision_widget.RELEASES.values()
            if r.widget == widget and any(r.matches(row) for row in rows)}


def _managed(release):
    """Only a separately reviewed host build can opt a launch into input settings."""
    return bool(release and release.aux_mask() and isinstance(HOST_SHA256, str)
                and re.fullmatch(r'[0-9a-f]{64}', HOST_SHA256)
                and (release.widget, release.version, release.package_sha256, release.worker_sha256,
                     release.aux_channels, HOST_SHA256) in getattr(vision_registry, 'MANAGED_INPUTS', ()))


def _assigned(observation, release):
    switch = observation.get('selector')
    return (_managed(release) and observation.get('state') == 'running'
            and observation.get('version') == release.version and not observation.get('pending')
            and observation.get('display') in DISPLAYS and not observation.get('selector_invalid')
            and isinstance(switch, dict) and switch.get('choices') == list(release.aux_channels)
            and type(switch.get('revision')) is int and 0 < switch['revision'] <= 2147483647
            and type(switch.get('channel')) is int and switch['channel'] in release.aux_channels)


def valid_input(value, release):
    return (_managed(release) and isinstance(value, dict)
            and value.keys() == {'revision', 'channel', 'nonce', 'roll', 'yaw', 'weight'}
            and type(value['revision']) is int and 0 < value['revision'] <= 2147483647
            and type(value['channel']) is int and value['channel'] in release.aux_channels
            and type(value['nonce']) is str and re.fullmatch(r'[1-9][0-9]{0,19}', value['nonce'])
            and int(value['nonce']) < 2**64 and type(value['roll']) is type(value['yaw']) is bool
            and type(value['weight']) is int and 0 <= value['weight'] <= 100)


def _read_input(text, release, target, switch):
    # Preserve all 64 bits of the launch identifier across JSON and JavaScript.
    prefix = (f"choices-v1 {release.widget} {target} {release.worker_sha256} "
              f"{switch['revision']} {switch['channel']} ")
    fields = re.fullmatch(re.escape(prefix) + r'([1-9][0-9]{0,19}) ([0-3]) (0|[1-9][0-9]?|100)\n',
                          text) if isinstance(text, str) else None
    if not fields or int(fields[1]) >= 2**64:
        raise AccessDenied('VISION_INPUT_UNVERIFIED')
    return dict(revision=switch['revision'], channel=switch['channel'], nonce=fields[1],
                roll=bool(int(fields[2]) & 1), yaw=bool(int(fields[2]) & 2), weight=int(fields[3]))


def _rank(release):
    return tuple(map(int, release.version.split('.')))


def _transition(action, wanted, current, pending):
    if action == 'status':
        return wanted is current is pending is None
    if not wanted:
        return False
    if action == 'recover':
        return wanted == (pending or current)
    if pending:
        return False
    if action == 'install':
        return current is None
    if not current:
        return False
    if action == 'input':
        return wanted == current and _managed(wanted)
    if action == 'selector':
        return wanted == current and bool(wanted.aux_mask())
    return ((action == 'update' and _rank(wanted) > _rank(current))
            or (action == 'rollback' and _rank(wanted) < _rank(current))
            or (action in ('unload', 'show', 'hide') and wanted == current))


def supported(widget, action, release_id):
    if action not in ACTIONS or not isinstance(release_id, str):
        return False
    choices = tuple(registered(widget).values())
    return any(release_id == item.release_id(target)
               and any(_transition(action, item, current, None) for current in (None, *choices))
               for item in choices for target in vision_widget.PROFILES)


def valid_selection(selection, release):
    return (isinstance(selection, dict) and selection.keys() == {'revision', 'channel'}
            and type(selection['revision']) is int and 0 <= selection['revision'] < 2147483647
            and type(selection['channel']) is int and release and release.aux_mask()
            and selection['channel'] in (0, *release.aux_channels))


def command(boot, widget, target, action='status', wanted=None, current=None, pending=None, selection=None):
    """Construct from typed host choices only. The service owns all receiver paths."""
    if (not boot or not HOST_SHA256 or widget not in vision_widget.FAMILIES
            or target not in vision_widget.PROFILES
            or any(r is not None and (r.widget != widget or vision_widget.RELEASES.get(r.name) != r)
                   for r in (wanted, current, pending))
            or not _transition(action, wanted, current, pending)):
        raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
    versions = ' '.join(r.version if r else '-' for r in (wanted, current, pending))
    if action == 'selector':
        if not valid_selection(selection, wanted):
            raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
        versions += f" {selection['revision']} {selection['channel']}"
    elif action == 'input':
        if selection is None:
            action, versions = 'input-read', wanted.version
        else:
            if not valid_input(selection, wanted):
                raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
            axes = int(selection['roll']) | (int(selection['yaw']) << 1)
            action = 'input-set'
            versions = (f"{wanted.version} {selection['revision']} {selection['channel']} "
                        f"{selection['nonce']} {axes} {selection['weight']}")
    elif selection is not None:
        raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
    return netrunner_boot_guard(boot) + f"""(
tool={HOST}
if [ ! -e "$tool" ] && [ ! -L "$tool" ]; then
    echo vision-host-unavailable
    exit 0
fi
test -f "$tool" && test -x "$tool" && test "$(readlink -f "$tool")" = "$tool" || exit 5
sum=$(sha256sum "$tool") || exit 5
test "${{sum%% *}}" = {HOST_SHA256} || exit 5
"$tool" {widget} {target} {action} {versions}
)"""


def verified_upload(script, data):
    """The SSH large-input exception accepts one exact job and its expected worker."""
    if not isinstance(data, bytes) or not isinstance(script, str) or HOST not in script:
        return False
    match = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', script)
    if not match:
        return False
    for widget in vision_widget.FAMILIES:
        choices = tuple(registered(widget).values())
        for wanted in choices:
            if len(data) != wanted.worker_bytes or sha256(data).hexdigest() != wanted.worker_sha256:
                continue
            for target in vision_widget.PROFILES:
                for action in UPLOAD:
                    for prior in (None, *choices):
                        if _transition(action, wanted, prior, None) and script == widget_session_command(
                                command(match[0], widget, target, action, wanted, prior)):
                            return True
    return False


def _parse(text, widget, target):
    if text == 'vision-host-unavailable\n':
        return {'profile': target, 'state': 'unknown', 'reason': 'vision_host_unavailable'}
    match = _STATUS.fullmatch(text) if isinstance(text, str) else None
    if not match or match[1] != widget or match[2] != target:
        raise AccessDenied('VISION_STATUS_UNVERIFIED')
    state, active, pending, display, worker, samples, outlines = match.groups()[2:9]
    invalid, revision, channel, pwm = match.groups()[9:]
    samples, outlines = int(samples), int(outlines)
    choices = registered(widget)
    known = {r.worker_sha256: r.version for r in choices.values()}
    known['-'] = None
    if (active not in known or pending not in known
            or (state == 'interrupted') != (pending != '-')
            or (state in ('running', 'runtime_unavailable') and active == '-')
            or (state == 'absent' and active != '-')
            or (state == 'running' and worker == '-')
            or (worker != '-' and (active == '-' or state == 'runtime_unavailable'))
            or (worker == '-' and (samples or outlines or display == 'submitted'))
            or (worker in ('centered', 'offset', 'partial') and not outlines)
            or outlines > samples or samples >= 2**64):
        raise AccessDenied('VISION_STATUS_UNVERIFIED')
    result = dict(profile=target, state=state, version=known[active], pending=known[pending],
                  worker=None if worker == '-' else worker, display=display,
                  samples=samples, outlines=outlines)
    release = choices.get(known[active])
    if bool(release and release.aux_mask()) != bool(invalid or revision is not None):
        raise AccessDenied('VISION_STATUS_UNVERIFIED')
    if invalid:
        if state not in ('runtime_unavailable', 'interrupted') or worker != '-':
            raise AccessDenied('VISION_STATUS_UNVERIFIED')
        result['selector_invalid'] = True
    if revision is not None:
        rev, ch, us = map(int, (revision, channel, pwm))
        if (rev > 2147483647 or (ch and (not rev or ch not in release.aux_channels))
                or (us and (not ch or worker == '-' or not 800 <= us <= 2200))):
            raise AccessDenied('VISION_STATUS_UNVERIFIED')
        result['selector'] = dict(revision=rev, channel=ch, pwm=us, choices=list(release.aux_channels))
    return result


def _permitted(observation, action, wanted):
    state = observation['state']
    if state == 'unknown':
        return False
    if state == 'interrupted':
        return (action == 'recover' and wanted.version == observation['pending']
                and (not observation.get('version') or observation.get('display') in DISPLAYS))
    if action == 'unload':
        return state in ('running', 'runtime_unavailable') and wanted.version == observation['version']
    if observation.get('selector_invalid'):
        return False
    if observation.get('display') not in DISPLAYS:
        return False
    if action == 'input':
        value = observation.get('input')
        return (_assigned(observation, wanted) and valid_input(value, wanted)
                and all(value[k] == observation['selector'][k] for k in ('channel', 'revision')))
    if action == 'selector':
        selector = observation.get('selector')
        return (state == 'running' and wanted.version == observation['version']
                and isinstance(selector, dict) and selector.get('choices') == list(wanted.aux_channels)
                and type(selector.get('revision')) is int and 0 <= selector['revision'] < 2147483647)
    if action in ('show', 'hide'):
        return (state == 'running' and wanted.version == observation['version']
                and (action == 'show') == (observation['display'] == 'hidden'))
    if action == 'recover':
        return state == 'runtime_unavailable' and wanted.version == observation['version']
    return ((action == 'install' and state == 'absent') or
            (action in ('update', 'rollback') and state == 'running'))


def _verified_result(before, after, action, wanted):
    if after['state'] in ('unknown', 'interrupted'):
        return False
    if action == 'unload':
        return after['state'] == 'absent'
    if action == 'recover' and before.get('pending'):
        if not before['version']:
            return after['state'] == 'absent' and after['version'] is None
        return (after['state'] == 'running' and after.get('display') in DISPLAYS
                and after['version'] in (before['version'], before['pending']))
    return (after['state'] == 'running' and after['version'] == wanted.version
            and after['display'] in DISPLAYS
            and (action not in ('show', 'hide') or
                 (after['display'] == 'hidden') == (action == 'hide')))


def manage(service, target, reviewed_target, boot, widget, action, release_id, library, selection=None):
    """Revalidate the requested transition inside the selected enrollment and read back."""
    binding, receiver = reviewed_target
    model = profile(receiver)
    if widget not in vision_widget.FAMILIES or model not in vision_widget.PROFILES:
        raise AccessDenied('VISION_PROFILE_UNSUPPORTED')
    if not boot:
        raise AccessDenied('WIDGET_BOOT_UNVERIFIED')
    choices = registered(widget)
    wanted = next((r for r in choices.values() if r.release_id(model) == release_id), None)
    if action in ('selector', 'input'):
        valid = valid_selection(selection, wanted) if action == 'selector' else (
            receiver['firmware'] == _INPUT_FIRMWARE and valid_input(selection, wanted))
        if not valid:
            raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
        selection = dict(selection)
    elif selection is not None:
        raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
    if ((action == 'status' and release_id is not None)
            or (action != 'status' and (not wanted or not supported(widget, action, release_id)))):
        raise AccessDenied('VISION_OPERATION_UNAVAILABLE')

    def check():
        service._require()
        enrollment.check()
        selected = service._selector.capture()
        if (selected.binding, service._widget_target_document(selected)) != reviewed_target:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')

    def invoke(script, data=None, *, switch=None):
        check()
        reply, observed = service._read_widget_session(
            enrollment, target, script, 20 if data else 12, source_data=data)
        check()
        check_netrunner_boot_reply(reply.get('stdout'))
        if observed.get('boot_id') != boot:
            raise AccessDenied('WIDGET_BOOT_CHANGED')
        if observed.get('receiver_id') != binding.receiver_identity:
            raise AccessDenied('RECEIVER_BINDING_CHANGED')
        if reply.get('rc') != 0:
            raise AccessDenied('VISION_STATUS_UNVERIFIED')
        if switch is not None:
            return _read_input(reply.get('stdout'), current, model, switch)
        return _parse(reply.get('stdout'), widget, model)

    with service.enrolled(target, key_type=None) as enrollment:
        status = command(boot, widget, model)
        before = invoke(status)
        current, pending = choices.get(before.get('version')), choices.get(before.get('pending'))

        def inspect(observation):
            if receiver['firmware'] != _INPUT_FIRMWARE or not _assigned(observation, current):
                raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
            script = command(boot, widget, model, 'input', current, current)
            return invoke(script, switch=observation['selector'])

        if (action in ('status', 'input') and receiver['firmware'] == _INPUT_FIRMWARE
                and _assigned(before, current)):
            before['input'] = inspect(before)
        if action == 'status':
            return before
        if (not _permitted(before, action, wanted)
                or not _transition(action, wanted, current, pending)):
            raise AccessDenied('VISION_OPERATION_UNAVAILABLE')
        if action == 'input':
            if any(selection[k] != before['input'][k] for k in ('revision', 'channel', 'nonce')):
                raise AccessDenied('VISION_SELECTION_CHANGED')
            script = command(boot, widget, model, action, wanted, current, pending, selection)
            applied = invoke(script, switch=before['selector'])
            if applied['nonce'] == selection['nonce'] or applied != dict(selection, nonce=applied['nonce']):
                raise AccessDenied('VISION_CHANGE_UNVERIFIED')
            # No retry on any ambiguous response. Recheck the running worker,
            # switch and new launch independently in this enrollment.
            after = invoke(status)
            if inspect(after) != applied:
                raise AccessDenied('VISION_CHANGE_UNVERIFIED')
            after['input'] = applied
            return after
        data = None
        if action in UPLOAD:
            if library is None:
                raise AccessDenied('VISION_PACKAGE_REQUIRED')
            data = vision_widget.read_worker(library, wanted, model)
        if action == 'selector' and (
                before['selector']['revision'] != selection['revision']
                or before['selector']['channel'] == selection['channel']):
            raise AccessDenied('VISION_SELECTION_CHANGED')
        script = command(boot, widget, model, action, wanted, current, pending, selection)
        applied = invoke(script, data)
        # Never replay a mutation on an ambiguous reply. Evidence comes from
        # another inventory reading in the same enrollment and boot.
        after = invoke(status)
        if action == 'selector' and not all(
                item.get('selector', {}).get('revision') == selection['revision'] + 1 and
                item.get('selector', {}).get('channel') == selection['channel']
                for item in (applied, after)):
            raise AccessDenied('VISION_CHANGE_UNVERIFIED')
        if (applied.get('version') != after.get('version')
                or not all(_verified_result(before, item, action, wanted) for item in (applied, after))):
            raise AccessDenied('VISION_CHANGE_UNVERIFIED')
        return after


def lifecycle(add, widgets, report, packages, bound):
    """Project fixed release offers. Recheck every condition again when clicked."""
    from .widget_sdk import PackageInvalid
    session = report.get('receiver_session')
    model = profile(report['receiver']) if bound else None
    for name in vision_widget.FAMILIES:
        rows = [p for p in packages if p.get('id') == name and p.get('kind') == 'unified'
                and p.get('source') == 'library']
        obs = (report.get('vision_inventory') or {}).get(name)
        if not isinstance(obs, dict):
            obs = {}
        if not rows and not obs.get('version') and not obs.get('pending'):
            continue
        if (not bound or model not in vision_widget.PROFILES or obs.get('profile') != model
                or obs.get('state') not in ('running', 'absent', 'runtime_unavailable', 'interrupted')):
            reason = ('receiver_state_unverified' if not bound else
                      'vision_profile_unsupported' if not model else obs.get('reason', 'vision_status_unverified'))
            obs = {'state': 'unknown', 'reason': reason}
        try:
            choices = registered(name)
        except (OSError, PackageInvalid):
            choices = {}
            obs = {'state': 'unknown', 'reason': 'vision_catalog_unavailable'}
        offers, importable = [], []
        current, pending = choices.get(obs.get('version')), choices.get(obs.get('pending'))
        if 'input' in obs and (report['receiver'].get('firmware') != _INPUT_FIRMWARE
                               or not current or not _permitted(obs, 'input', current)):
            obs = {key: value for key, value in obs.items() if key != 'input'}
        for release in sorted(choices.values(), key=_rank, reverse=True):
            available = any(p.get('name') == release.name and p.get('sha256') == release.package_sha256
                            and p.get('version') == release.version for p in rows)
            for action in ACTIONS:
                if not (_permitted(obs, action, release) and _transition(action, release, current, pending)):
                    continue
                if action in UPLOAD and not available:
                    if action == 'update':
                        importable.append(release.version)
                    continue
                offers.append(dict(action=action, version=release.version, id=release.release_id(model)))
        extra = ('recover', 'show', 'hide')
        if current and current.aux_mask():
            extra += ('selector',)
        if 'input' in obs:
            extra += ('input',)
        add(name, obs['state'], obs.get('version'), offers, extra_actions=extra)
        item = widgets[name]
        item['display_name'] = vision_widget.FAMILIES[name].label
        item['vision'] = obs
        if importable:
            item['importable_upgrades'] = importable
        live = None
        if (bound and type(session.get('observed_at_unix_ms')) is int
                and session['observed_at_unix_ms'] >= 0):
            live = session
        operations = {}
        for key, action in item['operations'].items():
            allowed = bool(live and action['available'])
            if not allowed:
                reason = 'receiver_state_unverified' if not live else obs.get('reason', action['reason'])
                if live and obs.get('display') == 'missing' and key in ('load', 'update', 'rollback'):
                    reason = 'vision_renderer_unavailable'
                action.update(available=False, offers=[], reason=reason)
            operations['vision.' + key] = {'available': allowed, 'reason': action['reason']}
        item['runtime_capabilities'] = {'schema': 'ascent.widget.runtime-capabilities.v1',
                                        'receiver_session': live, 'operations': operations}
