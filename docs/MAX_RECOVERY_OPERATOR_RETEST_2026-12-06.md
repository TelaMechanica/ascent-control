# MAX recovery operator retest — 2026-12-06

The operator reports that an Android device joined the selected MAX Wi-Fi
access point and that ATAK CoT and point dropping worked over that Wi-Fi
connection. The operator separately reports that Clear all CoT objects removed
the displayed objects, including players, and that the players returned later.
These are operator-reported outcomes. They do not establish the type or cause
of the earlier target that remained after a marker-only clear.

Earlier in the same recovery, the operator reported CoT and point dropping
from an Android device connected to the MAX Ethernet port, and WinTAK CoT
from the laptop to the MAX over USB/RNDIS. Those observations are independent
of the Wi-Fi retest. Cold-boot persistence, other receiver models, and a
readiness score are not established by these reports.

The recovery source built as AC+ 0.50.13 includes the MAX access-point DHCP
startup repair and guards unsafe Picker and NetRunner receiver unloads. The
exact application build used for each operator observation was not separately
captured; do not infer it from this note. Ownship's synthetic no-fix RNDIS
egress and stale cutoff were checked separately; live-aircraft position and
Wi-Fi egress were not established by that test.
