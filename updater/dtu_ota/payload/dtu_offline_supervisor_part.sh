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
# The guard writes its state only after a verified reset, so the age of that
# entry is the age of the last successful reset.
OFFLINE_GUARD_MAX_AGE=${OFFLINE_GUARD_MAX_AGE:-90}
# *(int *)0x936a8: 0 until the service had its first MQTT connection.
OFFLINE_MQTT_INIT_ADDR=603816
OFFLINE_START_TIMEOUT=${OFFLINE_START_TIMEOUT:-600}
# Everything specific to the offline mode, collected for the diagnostic package.
OFFLINE_LOG=$RUN_DIR/offline-mode.log
OFFLINE_LATE_MARKER=$RUN_DIR/offline-late-success.boot
OFFLINE_RESTORE=
OFFLINE_GUARD_WANTED=false OFFLINE_OWN_RESET=0 OFFLINE_NEXT_CHECK=0 OFFLINE_NEXT_GUARD_START=0
OFFLINE_HOOK_SINCE= OFFLINE_LOOP_LOGGED=false

offline_note() {
    log_event "offline: $1"
    printf 'uptime=%s time=%s %s\n' "$(uptime_seconds)" "$(date +%s)" "$1" >> "$OFFLINE_LOG" 2>/dev/null || true
}

offline_service_state_text() {
    os_state=$(service_local_state "$1") || { printf 'state=unreadable'; return; }
    # shellcheck disable=SC2086
    printf 'run_step=%s dtu_state=%s board_step=%s uart=%s' $os_state
    printf ' mqtt_init=%s seconds_offline=%s' \
        "$(read_process_u32 "$1" "$OFFLINE_MQTT_INIT_ADDR")" "$(read_process_u32 "$1" "$OFFLINE_COUNTER_ADDR")"
}

offline_never_connected() {
    test "$(read_process_u32 "$1" "$OFFLINE_MQTT_INIT_ADDR")" = 0
}

offline_mode_active() {
    # Run step 11 without any MQTT connection since service start exists only
    # after the hook forced it. A fresh offline service has 5 or 7.
    offline_never_connected "$1" && test "$(read_process_u8 "$1" "$DTU_RUN_STEP_ADDR")" = 11
}

offline_service_build_ok() {
    # Hash of the running program. Read through /proc, because the vendor
    # watchdog counts every command line that contains the service name.
    test -f /data/phnixIot4G.tls-lab && return 0
    test "$(sha256sum < "/proc/$1/exe" 2>/dev/null | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE_FIXED"
}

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
        case "$(read_process_u32 "$current" "$OFFLINE_MQTT_INIT_ADDR")" in
            0) ;;
            '') return 3 ;;
            *) terminal_result failed failed service-ready-wait 84 offline_mode_dtu_online "The LTE service is or was connected to the cloud since its start (code 149); the offline mode was refused before any hook or OTA action." ;;
        esac
        ready_state=$(service_local_state "$current") || return 3
        case "$ready_state" in
            *" 12 0")
                if service_idle_flags_ok "$current"; then
                    stable=$((stable + 1))
                    if test "$stable" -ge 2; then
                        offline_note "ready service_pid=$current $(offline_service_state_text "$current")"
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
        # The time limit ends only a guard whose runner is gone.
        test "$((guard_now - guard_start))" -lt "$OFFLINE_GUARD_MAX_SECONDS" ||
            runner_identity "$(cat "$PID_FILE" 2>/dev/null)" "$RUN_ID" || {
                offline_note "guard time limit reached without a runner; the service will restart the DTU after 30 minutes offline"
                break
            }
        test "$(status_bool terminal)" != true || break
        if test -z "$guard_pid" || test "$(process_identity "$guard_pid")" != "$guard_identity"; then
            # Searched only after a change: the vendor watchdog counts every
            # command line that contains the service name.
            guard_pid=$(single_service_pid) || guard_pid=
            guard_identity=$(process_identity "$guard_pid")
            test -z "$guard_pid" || offline_service_build_ok "$guard_pid" || {
                offline_note "guard: pid $guard_pid does not run the expected service build"
                guard_pid=
            }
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
            offline_note "guard active pid/uptime/service/seconds_offline=$(cat "$OFFLINE_GUARD_STATE" 2>/dev/null)"
            OFFLINE_GUARD_WANTED=true
            return 0
        fi
    done
    return 1
}

offline_guard_stop() {
    offline_guard_alive || return 0
    kill -TERM "$ga_pid" 2>/dev/null || true
}

offline_last_reset() {
    # Uptime of the last verified reset, by the guard or by this process.
    lr_pid= lr_uptime= lr_rest=
    read -r lr_pid lr_uptime lr_rest 2>/dev/null < "$OFFLINE_GUARD_STATE" || lr_uptime=
    case "$lr_uptime" in ''|*[!0-9]*) lr_uptime=0 ;; esac
    test "$lr_uptime" -ge "$OFFLINE_OWN_RESET" || lr_uptime=$OFFLINE_OWN_RESET
    printf '%s\n' "$lr_uptime"
}

offline_guard_ensure() {
    # Called from the monitoring loops of the live runner only. A running
    # guard process is not enough: its last verified reset must be recent.
    test "$ACTION" = run && test "$OFFLINE_GUARD_WANTED" = true || return 0
    ge_now=$(uptime_seconds)
    case "$ge_now" in ''|*[!0-9]*) return 0 ;; esac
    test "$ge_now" -ge "$OFFLINE_NEXT_CHECK" || return 0
    OFFLINE_NEXT_CHECK=$((ge_now + 10))
    offline_log_wait_loop
    ge_alive=false
    ge_uptime=
    offline_guard_alive && ge_alive=true
    read -r ge_pid ge_uptime ge_rest 2>/dev/null < "$OFFLINE_GUARD_STATE" || ge_uptime=
    case "$ge_uptime" in ''|*[!0-9]*) ge_uptime=0 ;; esac
    if test "$ge_alive" = true && test "$((ge_now - ge_uptime))" -le "$OFFLINE_GUARD_MAX_AGE"; then
        return 0
    fi
    # The guard is gone, hangs or cannot write: reset the counter from here.
    ge_age=$((ge_now - $(offline_last_reset)))
    ge_ok=false
    if ge_service=$(single_service_pid) && offline_service_build_ok "$ge_service" &&
       ge_value=$(offline_guard_reset "$ge_service"); then
        ge_ok=true
        OFFLINE_OWN_RESET=$ge_now
    fi
    test "$ge_now" -ge "$OFFLINE_NEXT_GUARD_START" || return 0
    OFFLINE_NEXT_GUARD_START=$((ge_now + 60))
    if test "$ge_ok" != true; then
        offline_note "WARNING reboot counter could not be reset; last success ${ge_age}s ago, guard_alive=$ge_alive"
        test "$ge_alive" != true || return 0
    else
        offline_note "guard_alive=$ge_alive without a recent reset; counter $ge_value reset by the runner, last success ${ge_age}s ago"
        # It does not react any more: replace our own process.
        test "$ge_alive" != true || kill -KILL "$ga_pid" 2>/dev/null || true
    fi
    offline_guard_start || offline_note "guard could not be started; the runner keeps resetting the counter"
}

offline_log_wait_loop() {
    # Name the loop in which the hook found the cloud thread (from gdb.log).
    test "$OFFLINE_LOOP_LOGGED" != true || return 0
    wl_line=$(grep 'PHNIX offline yield' "$HOOK_RUNTIME/gdb.log" 2>/dev/null | tail -n 1)
    test -n "$wl_line" || return 0
    OFFLINE_LOOP_LOGGED=true
    case "$wl_line" in
        *pc=0x1fc74*) wl_name="no network registration" ;;
        *pc=0x1fce0*) wl_name="IMEI not read" ;;
        *pc=0x1fd78*) wl_name="registered, no cloud credentials" ;;
        *pc=0x1fdd0*) wl_name="credentials, no MQTT" ;;
        *pc=0x1fe40*) wl_name="yield loop" ;;
        *) wl_name=unknown ;;
    esac
    offline_note "wait loop: $wl_name (${wl_line#PHNIX offline yield })"
}

offline_start_deadline() {
    # The breakpoint limit of the hook counts hits only. Without any hit GDB
    # would wait forever, so the time until the mainboard accepts the order is
    # limited here. It uses the same recovery path as an abort by the user.
    test "$ABORT_ALLOWED" = true && test "$terminal" != true && ! test -f "$ABORT" || return 0
    sd_now=$(uptime_seconds)
    case "$sd_now" in ''|*[!0-9]*) return 0 ;; esac
    test -n "$OFFLINE_HOOK_SINCE" || OFFLINE_HOOK_SINCE=$sd_now
    test "$((sd_now - OFFLINE_HOOK_SINCE))" -ge "$OFFLINE_START_TIMEOUT" || return 0
    kill -0 "$HOOK_PID" 2>/dev/null || return 0
    offline_note "start timeout after ${OFFLINE_START_TIMEOUT}s in phase $phase"
    if restore_original_confirmed "$RUN_DIR/recovery-status.json"; then
        RECOVERY=completed STATE_RESTORED=true
        terminal_result recovery-completed failed offline-start-timeout 132 offline_start_timeout "The update could not be handed to the LTE service within ${OFFLINE_START_TIMEOUT} seconds; no firmware was transferred and the original state was restored."
    fi
    # Accepted by the mainboard in this very moment: the update goes on.
    test ! -e "$HOOK_RUNTIME/original-service-owns" && test ! -e "$HOOK_RUNTIME/transfer-started" || return 0
    STATE_RESTORED=false
    guarded_result recovery-required recovery-required 131 restore_unconfirmed "Start timeout; the restore was not unambiguously confirmed. Lock and diagnostics retained."
}

offline_wait_debugger_gone() {
    dg_wait=0
    while { test "${HOOK_PID:-0}" -gt 1 && process_live_non_zombie "$HOOK_PID"; } || debugger_processes_running; do
        test "$dg_wait" -lt 40 || return 1
        sleep 2
        dg_wait=$((dg_wait + 2))
    done
}

offline_restore_service() {
    # $1: result type. Ends the offline mode: the cloud thread is parked, run
    # step 11 is forced, and only a new service process clears both. Never
    # changes the board result. Sets OFFLINE_RESTORE and DTU_OPERATION_RESTORED.
    or_result=$1
    or_hooked=$SERVICE_PID
    OFFLINE_RESTORE=required DTU_OPERATION_RESTORED=false
    ABORT_ALLOWED=false
    offline_log_wait_loop
    offline_wait_debugger_gone || {
        offline_note "result=$or_result: debugger still active; service not restarted"
        return 1
    }
    # A restore after the injection already replaced the process; the vendor
    # watchdog may need a moment to start the new one.
    or_wait=0
    until or_pid=$(single_service_pid); do
        test "$or_wait" -lt 30 || {
            offline_note "result=$or_result: no unique service process; service not restarted"
            return 1
        }
        sleep 2
        or_wait=$((or_wait + 2))
    done
    offline_note "before restore: result=$or_result service_pid=$or_pid $(offline_service_state_text "$or_pid") last_reset_uptime=$(offline_last_reset)"
    if test "$or_pid" != "$or_hooked" && ! offline_mode_active "$or_pid"; then
        SERVICE_PID=$or_pid SERVICE_IDENTITY= OFFLINE_RESTORE=not-needed
    else
        # Never interrupt a board transfer. 12 is idle. In 10 the service only
        # retries its failure report to the cloud (also after an equal
        # version), which cannot succeed offline.
        case "$(read_process_u8 "$or_pid" "$BOARD_OTA_STEP_ADDR")" in
            10|12) ;;
            *)
                offline_note "result=$or_result: mainboard step is not idle; service not restarted"
                return 1
                ;;
        esac
        # Other actions run without a runner. Their status must stay in the
        # guarded phase, or a parallel status read reports a lost runner.
        test "$ACTION" != run ||
            must_write_status running offline-service-restart false "" "Restarting the LTE service to end the offline mode."
        restart_service || {
            or_rc=$?
            offline_note "result=$or_result: service restart failed (code $or_rc)"
            return 1
        }
        SERVICE_IDENTITY= OFFLINE_RESTORE=restarted
    fi
    if offline_mode_active "$SERVICE_PID" || ! communication_cleanup_verified false; then
        OFFLINE_RESTORE=required
        offline_note "result=$or_result: service pid=$SERVICE_PID runs, but its normal operation is not confirmed"
        return 1
    fi
    DTU_OPERATION_RESTORED=true
    offline_note "after restore: $OFFLINE_RESTORE service_pid=$SERVICE_PID"
    if test "$or_result" = success && test ! -f /data/phnixIot4G.tls-lab; then
        fv_wait=0
        while test "$fv_wait" -lt 120; do
            version_evidence
            test "$TARGET_VERSION_CONFIRMED" != true || break
            sleep 5
            fv_wait=$((fv_wait + 5))
        done
    fi
    return 0
}

offline_before_terminal() {
    # First step of every terminal result. Whatever ends a run after the hook
    # was started must not leave the service in the offline mode.
    case "$ACTION" in run|recover-communication) ;; *) return 0 ;; esac
    test "$ACTION" != run || test -f "$RUN_DIR/hook.pid" || { offline_guard_stop; return 0; }
    offline_restore_service "$1" || true
    offline_guard_stop
}

offline_late_verified() {
    # Late success after the completion guard. The marker keeps the proof when
    # the restart already replaced the process that it was bound to.
    if test -f "$OFFLINE_LATE_MARKER"; then
        test "$(cat "$OFFLINE_LATE_MARKER")" = "$(boot_fingerprint)"
        return
    fi
    test -f "$RUN_DIR/completion-guard" && late_hook_completion_verified
}

offline_late_start() {
    # The service restart takes longer than a status read may take, so a
    # separate process finishes the run. It takes over the control lock.
    control_lock_release
    "$SHELL_BIN" "$0" offline-finish "$RUN_ID" </dev/null >/dev/null 2>&1 &
}

offline_finish_action() {
    trap '' HUP
    control_lock_acquire || exit 0
    trap control_lock_release EXIT
    test "$(status_bool terminal)" = false && test "$(status_string phase)" = recovery-required || exit 0
    load_status_state
    SERVICE_PID=$STORED_SERVICE_PID
    offline_late_verified || exit 0
    boot_fingerprint > "$OFFLINE_LATE_MARKER" || exit 0
    BOARD_STEP=12
    offline_note "late success verified; ending the offline mode"
    SERVICE_PID=$STORED_SERVICE_PID
    offline_restore_service success || true
    offline_guard_stop
    finalize_late_hook_success
}
