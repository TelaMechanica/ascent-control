# Recover the Ascent VRX Max WF clock after power loss

AC+ checks the receiver clock when a directly attached, enrolled Ascent VRX Max WF connects. The currently qualified profile is Ascent VRX Max WF firmware 19.2.17. The hardware check also verifies the running stock executable and RTC driver. Allow AC+ to finish connecting with the PC set to correct UTC. On a healthy receiver the check reads the clocks and the existing hook. A receiver with a stale external calendar or a missing approved hook needs one commissioning pass.

Stock firmware reads a separate calendar in fixed UTC+8 and sets Linux UTC during startup. The kernel can initially read a 2017 date from the RK817. The boot hook waits for Linux and the external calendar to agree, then copies UTC back to the reset RK817. The hook and the external calendar work without a laptop. A receiver that loses every valid time source needs trusted UTC again.

For an independent retest, close AC+, disconnect all receiver power and USB, wait for the intended interval, and restore main power alone. Read the external calendar, Linux UTC and the RK817 through a read-only observer before another sync. Record the actual interval and firmware profile. An Ascent VRX Max WF running 19.2.17 recovered all three clocks after a timed five-minute disconnection. The backup component and its maximum lifetime remain unknown. Ascent VRX Max HF, other firmware versions and other board revisions need their own qualification.

## Manual commissioning through existing maintenance access

Transfer the two files from `tools/max_rtc` through the receiver's established authenticated management connection. Supply the current Unix UTC seconds from a trusted host and the current boot ID from the enrolled receiver. The files must retain their original contents. Run the following in the directory on the receiver that contains both files.

```sh
sh ./commission.sh inspect "$trusted_utc_epoch" "$selected_boot_id" ./S99y-ascent-rtc
sh ./commission.sh apply "$trusted_utc_epoch" "$selected_boot_id" ./S99y-ascent-rtc
```

Set `trusted_utc_epoch` to the output of `date -u +%s` on the trusted host immediately before each call. Obtain `selected_boot_id` from `/proc/sys/kernel/random/boot_id` on the selected receiver during that same boot. A successful apply prints `MAX_RTC_VERIFIED`. An existing unrecognized hook, a pending vendor timestamp file, a stopped oscillator or a busy bus stops the operation. Once commissioned, the next power-supply-only boot should produce a successful `ascent-rtc` log entry if the PMIC again starts at the reset date. If rollback is needed, verify the installed hook's SHA-256 before removing the added `/etc/init.d/S99y-ascent-rtc` file. Its approved digest is `ee7851f3997c1e868ff8ba7e942d293e438c3289b1c7853a1d36ada0fba4f753`.

Run the focused host checks with `python -m pytest tests/test_max_wf_rtc.py tests/test_max_wf_commission.py tests/test_max_rtc_handoff.py`.
