#!/bin/sh
# Receiver-local foreground supervisor. The caller owns startup registration.
# It manages only its own child and never stops Picker, Mapster, or the UART tap.
set -u
daemon=/usrdata/ascent/ownship/ascent_ownship
child=
stopping=0
stop() {
    stopping=1
    if [ -n "$child" ]; then kill -TERM "$child" 2>/dev/null || :; fi
}
trap stop TERM INT HUP
while [ "$stopping" -eq 0 ]; do
    "$daemon" & child=$!
    wait "$child" || :
    child=
    [ "$stopping" -eq 0 ] || break
    sleep 2 & child=$!
    wait "$child" || :
    child=
done
exit 0
