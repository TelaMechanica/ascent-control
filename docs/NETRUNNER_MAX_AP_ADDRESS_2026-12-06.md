# MAX NetRunner access point: primary address repair

The operator reported that access point startup reached process verification
but did not become usable on a selected MAX receiver. The existing diagnostic
combined hostapd and DHCP ownership failures into a single result.

A bounded, authorized receiver fixture confirmed that hostapd reached its
enabled state, while the DHCP daemon exited with an interface-address error.
The existing AP script had added the IPv4 address with an alias label. On this
receiver the DHCP daemon's interface query could not find that address on the
primary interface. The repair assigns the same reviewed AP address as the
primary interface address. Stop and cleanup require the exact expected single
address and refuse to remove foreign or sibling addresses; they do not flush
the interface. Hostapd and DHCP ownership failure phases are reported
separately. A bounded process-ownership wait handles delayed daemon startup;
an absent PID file can only be recovered from one process whose arguments
include the exact private session configuration path.

After the repair, a second authorized fixture using temporary generated network
credentials confirmed the AP process enabled, DHCP running, and the expected
address present. The guarded stop completed. Follow-up checks confirmed the
same receiver boot, unchanged saved OFF policy, unchanged prior radio admin
state, and no remaining Wi-Fi daemons, AP address, or temporary session
directory. Fixture credentials were not recorded and were not retained.

This evidence does not establish a client association, WPA handshake, DHCP
lease, reboot persistence, or CoT delivery over Wi-Fi; each remains a separate
live test. It also does not qualify Pro or Classic receiver behavior.
