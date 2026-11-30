"""Command fingerprints for unloading the reviewed independent MAX Picker package."""

from .reviewed_receiver_program import ReceiverProgram


_STATUS_STEPS = {
    '1c72132296b680bd09e337dc3e8465b64f93e66e068945e71c4be55279e45077': 20,
    '00ebdc4ecb6b6c86cd018ce3d246f4962b219f78d69f625e860b0a594d24f813': 5,
}

PICKER_MAX_UNLOAD = ReceiverProgram(
    # Picker 94ba4e3. A new desktop package needs a separate command review.
    'a57a57d6cf6ae718ef6722bfcf66cf1fce3cb1367ac6cdc591ded1a654ba4b69',
    ('host/picker_deploy.py', 'host/caddx_picker_runtime.py'),
    'picker_deploy',
    'unload',
    {
        **_STATUS_STEPS,
        '5852e5f672978d8b975287fbcdffc36e2cf62bd18d9a89766d47bd140e09a860': 20,
        'b24046cc09af1c6c352532de122765f3f37c6bdd3b5a511d149c0b7f4ddc8443': 12,
        'ff439a2a3f4e1f490da9af3bed98d8b08f14cf52df9558a8162bd3d702c4c7ee': 20,
        'b4465680eea7906f1572627bb6eb86f91f94835e64b1fcd393181c3353fad048': 35,
        '2fadf6d7073074bf50ef26c7a75771b5e9bbddc8d33f86d94aea55357dade474': 12,
    },
)
