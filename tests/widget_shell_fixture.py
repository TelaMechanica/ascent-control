"""Run the delivery handshake before redirecting receiver paths into test storage."""
from ascent_core.receiver_ssh import _WidgetDelivery, _capture_keyscan


def local_widget_shell(capture):
    def invoke(args, env, **options):
        delivery = options.get('source')
        if isinstance(delivery, _WidgetDelivery):
            # Stop at the verified command boundary. The test supplies local
            # paths and process fixtures before executing the received script.
            launcher = args[-1]
            assert launcher.endswith('exec sh -c "$job"')
            inspect = launcher.removesuffix('exec sh -c "$job"') + 'printf %s "$job"'
            code, data = _capture_keyscan(['sh', '-c', inspect], None, source=delivery,
                                          timeout=5, limit=65536)
            assert code == 0 and delivery.started and data == delivery.payload
            args = [*args[:-1], data.decode()]
            del options['source']
        return capture(args, env, **options)
    return invoke
