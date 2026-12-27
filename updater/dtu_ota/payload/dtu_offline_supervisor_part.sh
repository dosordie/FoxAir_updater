# Offline mode, supervisor part. NOT a standalone script: offline.py inserts it
# into a copy of the V1.2 supervisor, directly before the action dispatch. The
# functions below replace the online versions of the same name.
#
# Scope: DTU V1.2 without mobile service or cloud, SIM readable. All board-side
# success criteria (C36E 5, step 12, detach checks) stay unchanged.
OFFLINE_COUNTER_ADDR=624940
OFFLINE_PRODUCT_KEY_ADDR=609976
OFFLINE_GUARD_INTERVAL=${OFFLINE_GUARD_INTERVAL:-20}
OFFLINE_GUARD_MAX_SECONDS=21600
OFFLINE_GUARD_STATE=$RUN_DIR/offline-guard.state

offline_product_key_ok() {
    # Printable ProductKey in RAM: the service has talked to the mainboard.
    ok_key=$(dd if="/proc/$1/mem" bs=1 skip="$OFFLINE_PRODUCT_KEY_ADDR" count=8 2>/dev/null | od -An -v -tx1 2>/dev/null | tr -d ' \r\n')
    printf '%s\n' "$ok_key" | grep -Eq '^(3[0-9]|4[1-9a-f]|5[0-9a]|6[1-9a-f]|7[0-9a]){8}$'
}

service_idle_flags_ok() {
    # Like the online check, but run step 5 (no network) and 7 (network, no
    # credentials or MQTT) also count as idle.
    si_pid=$1
    test "$(read_process_u8 "$si_pid" "$BOARD_OTA_STEP_ADDR")" = 12 || return 1
    case "$(read_process_u8 "$si_pid" "$DTU_RUN_STEP_ADDR")" in 5|7|11) ;; *) return 1 ;; esac
    offline_product_key_ok "$si_pid" || return 1
    for si_addr in $OTA_IDLE_FLAG_ADDRS; do
        test "$(read_process_u8 "$si_pid" "$si_addr")" = 0 || return 1
    done
    return 0
}

wait_for_service_ready() {
    timeout=${1:-$SERVICE_READY_TIMEOUT}
    confirm_delay=${2:-$SERVICE_READY_CONFIRM_DELAY}
    elapsed=0
    stable=0
    ready_state=unknown
    while test "$elapsed" -lt "$timeout"; do
        current=$(single_service_pid) || return 2
        test "$current" = "$SERVICE_PID" || return 2
        test "$(awk '/^TracerPid:/ {print $2}' /proc/$current/status 2>/dev/null)" = 0 || return 2
        ready_state=$(service_local_state "$current") || return 3
        case "$ready_state" in
            *" 12 0")
                if service_idle_flags_ok "$current"; then
                    stable=$((stable + 1))
                    if test "$stable" -ge 2; then
                        log_event "offline readiness confirmed run_step/dtu_state/board_step/uart=$ready_state"
                        offline_guard_start && return 0
                        terminal_result failed failed service-ready-wait 84 offline_guard_failed "The 30-minute reboot timer of the LTE service could not be held; no hook or OTA action was started."
                    fi
                    sleep "$confirm_delay"
                    elapsed=$((elapsed + confirm_delay))
                    continue
                fi
                ;;
        esac
        stable=0
        sleep 2
        elapsed=$((elapsed + 2))
    done
    if offline_product_key_ok "$current"; then or_key=read; else or_key=missing; fi
    log_event "offline readiness timeout run_step/dtu_state/board_step/uart=$ready_state product_key=$or_key"
    return 1
}

offline_guard_reset() {
    # One aligned 4-byte write, so it cannot mix with the service's own
    # increment. Prints the value found before the reset.
    og_pid=$1
    og_before=$(read_process_u32 "$og_pid" "$OFFLINE_COUNTER_ADDR") || return 1
    dd if=/dev/zero of="/proc/$og_pid/mem" bs=4 seek="$((OFFLINE_COUNTER_ADDR / 4))" count=1 conv=notrunc 2>/dev/null || return 1
    og_after=$(read_process_u32 "$og_pid" "$OFFLINE_COUNTER_ADDR") || return 1
    test "$og_after" -le 5 || return 1
    printf '%s\n' "$og_before"
}

offline_guard_action() {
    # The V1.2 service reboots the DTU after 1800 s without cloud, counted
    # from service start. That would hit the end of a normal transfer. This
    # small process outlives the supervisor on purpose: also a guarded run
    # must not be cut off by that reboot. It ends with the run or the boot.
    guard_boot=$(boot_fingerprint)
    guard_start=$(uptime_seconds)
    guard_failures=0 guard_pid= guard_identity=
    while test "$(boot_fingerprint)" = "$guard_boot" && test -r "$STATUS"; do
        guard_now=$(uptime_seconds)
        test "$((guard_now - guard_start))" -lt "$OFFLINE_GUARD_MAX_SECONDS" || break
        test "$(status_bool terminal)" != true || break
        if test -z "$guard_pid" || test "$(process_identity "$guard_pid")" != "$guard_identity"; then
            # Searched only after a change: the vendor watchdog counts every
            # command line that contains the service name.
            guard_pid=$(single_service_pid) || guard_pid=
            guard_identity=$(process_identity "$guard_pid")
        fi
        if test -n "$guard_pid" && guard_value=$(offline_guard_reset "$guard_pid"); then
            guard_failures=0
            printf '%s %s %s %s\n' "$$" "$guard_now" "$guard_pid" "$guard_value" > "$OFFLINE_GUARD_STATE.new" &&
                mv "$OFFLINE_GUARD_STATE.new" "$OFFLINE_GUARD_STATE"
        else
            # Expected for a moment while the service restarts.
            guard_failures=$((guard_failures + 1))
            test "$((guard_failures % 6))" != 1 || log_event "offline guard: counter not reset (service_pid=${guard_pid:-none} failures=$guard_failures)"
        fi
        # Short naps: the process ends soon after the run, so it does not
        # block the cleanup of the finished run.
        guard_nap=0
        while test "$guard_nap" -lt "$OFFLINE_GUARD_INTERVAL" && test "$(status_bool terminal)" != true; do
            sleep 2
            guard_nap=$((guard_nap + 2))
        done
    done
    log_event "offline guard ended"
}

offline_guard_alive() {
    ga_pid= ga_rest=
    read -r ga_pid ga_rest 2>/dev/null < "$OFFLINE_GUARD_STATE" || return 1
    case "$ga_pid" in ''|*[!0-9]*) return 1 ;; esac
    ga_cmd=$(tr '\000' ' ' < "/proc/$ga_pid/cmdline" 2>/dev/null || true)
    case "$ga_cmd" in *dtu_ota_supervisor.sh*" offline-guard $RUN_ID"*) return 0 ;; esac
    return 1
}

offline_guard_start() {
    rm -f "$OFFLINE_GUARD_STATE"
    "$SHELL_BIN" "$0" offline-guard "$RUN_ID" </dev/null >/dev/null 2>&1 &
    gs_wait=0
    while test "$gs_wait" -lt 10; do
        sleep 1
        gs_wait=$((gs_wait + 1))
        if offline_guard_alive; then
            log_event "offline guard active pid/uptime/service/seconds_offline=$(cat "$OFFLINE_GUARD_STATE" 2>/dev/null)"
            return 0
        fi
    done
    return 1
}

offline_guard_stop() {
    offline_guard_alive || return 0
    kill -TERM "$ga_pid" 2>/dev/null || true
}

offline_guard_ensure() {
    # Called from the monitoring loops of the live runner only.
    test "$ACTION" = run && test "$ORIGINAL_AUTH" = true || return 0
    offline_guard_alive && return 0
    log_event "offline guard missing; starting it again"
    offline_guard_start || log_event "offline guard could not be restarted"
}

offline_finish_service() {
    # After confirmed board success the cloud thread is still parked and run
    # step 11 is still forced. A normal service restart clears both. It never
    # changes the board result, and the fresh process reads the version again.
    must_write_status running offline-service-restart false "" "Board success confirmed; restarting the LTE service to clear the offline mode."
    if restart_service; then
        SERVICE_IDENTITY=
        log_event "offline mode cleared by service restart pid=$SERVICE_PID"
        fv_wait=0
        test ! -f /data/phnixIot4G.tls-lab || fv_wait=120
        while test "$fv_wait" -lt 120; do
            version_evidence
            test "$TARGET_VERSION_CONFIRMED" != true || break
            sleep 5
            fv_wait=$((fv_wait + 5))
        done
        offline_guard_stop
        return 0
    fi
    offline_guard_stop
    DTU_OPERATION_RESTORED=false
    log_event "service restart after offline update not confirmed; a DTU restart clears the offline mode"
    return 1
}
