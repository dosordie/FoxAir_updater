#!/system/bin/sh
# Experimental V1.0 FoxAir DTU OTA supervisor. Android /system/bin/sh + BusyBox 1.23 compatible.
set -u
umask 077

BASE=/data/foxair_ota_runner
RUNS=$BASE/runs
LOCK=$BASE/active.lock
SCHEMA=foxair-dtu-ota-run-v1
PACKAGE_SCHEMA=foxair-dtu-ota-package-v1
SERVICE=/data/phnixIot4G
HOOK_RUNTIME=/tmp/phnix_ota_hook
EXPECTED_BUILD_FIXED=d25ea21f8c4edc95c820c570da4a3399d8bd1cbc
EXPECTED_SERVICE_FIXED=57B415B0143F598E81BCCB9D5D5C4EE848DF817B79DC1493C3CFDB6D8C96409C
SERVICE_READY_TIMEOUT=120
SERVICE_RESTART_TIMEOUT=120
SERVICE_READY_CONFIRM_DELAY=3
RECOVERY_RESUME_TIMEOUT=1200
C5A8_STALL_TIMEOUT=1200
RECOVERY_MAX_ATTEMPTS=3
DTU_RUN_STEP_ADDR=1216905
DTU_STA_ADDR=1216906
BOARD_OTA_STEP_ADDR=1217276
UART_SEND_FLAG_ADDR=657192
# v0.5.5 passive board identity (C544 handler fields, otaDeviceInfo+0x235/+0x23E).
# Idle flags (FoxAir_private b66ee20): ota_info is separate from sys_para in
# V1.0 (base 0x1292E4) and the app layout is shifted against V1.2, so these are
# the V1.0 equivalents of the V1.2 set: ota_info[0x00]/[0x0A]/[0x16] and
# "board transfer active" app+3 (0x129183; V1.2 app+1).
# The V1.0 worker additionally needs a connected MQTT session (RE 14.2, 0x1CFDC).
BOARD_SW_CODE_ADDR=658557
BOARD_SW_VERSION_ADDR=658566
OTA_IDLE_FLAG_ADDRS="1217252 1217262 1217274 1216898 1216899"
REQUIRE_MQTT_READY=true
SHELL_BIN=/system/bin/sh
test -x "$SHELL_BIN" || SHELL_BIN=/bin/sh

ACTION=${1:-}
RUN_ID=${2:-}
case "$RUN_ID" in ''|*[!A-Za-z0-9._-]*) echo "ERROR: invalid run_id" >&2; exit 2 ;; esac

RUN_DIR=$RUNS/$RUN_ID
PAYLOAD=$RUN_DIR/payload
PACKAGE=$RUN_DIR/package.json
PACKAGE_SHA_FILE=$RUN_DIR/package.sha256
STATUS=$RUN_DIR/status.json
RESULT=$RUN_DIR/result.json
LOG=$RUN_DIR/runner.log
PID_FILE=$RUN_DIR/runner.pid
HOOK=$PAYLOAD/runtime_hook
HOOK_STATUS=$RUN_DIR/hook-status.json
HOOK_LOG=$RUN_DIR/hook.log
C36E_EVENTS_FILE=$RUN_DIR/c36e-events.log
COMMAND=$PAYLOAD/ota-command.json
FIRMWARE=$PAYLOAD/firmware.bin
ABORT=$RUN_DIR/abort.request

json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g; s/[[:cntrl:]]/ /g'; }
json_string() { sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" "$PACKAGE" | head -n 1; }
json_number() { sed -n "s/.*\"$1\":\([0-9][0-9]*\).*/\1/p" "$PACKAGE" | head -n 1; }
json_bool() { sed -n -e "s/.*\"$1\":\(true\).*/\1/p" -e "s/.*\"$1\":\(false\).*/\1/p" "$PACKAGE" | head -n 1; }
status_string() { sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" "$STATUS" 2>/dev/null | head -n 1; }
status_bool() { sed -n -e "s/.*\"$1\":\(true\).*/\1/p" -e "s/.*\"$1\":\(false\).*/\1/p" "$STATUS" 2>/dev/null | head -n 1; }
status_number() { sed -n "s/.*\"$1\":\([0-9][0-9]*\).*/\1/p" "$STATUS" 2>/dev/null | head -n 1; }
hook_string() { printf '%s\n' "$HOOK_SNAPSHOT" | sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" | head -n 1; }
hook_bool() { printf '%s\n' "$HOOK_SNAPSHOT" | sed -n -e "s/.*\"$1\":\(true\).*/\1/p" -e "s/.*\"$1\":\(false\).*/\1/p" | head -n 1; }
hook_number() { printf '%s\n' "$HOOK_SNAPSHOT" | sed -n "s/.*\"$1\":\([0-9][0-9]*\).*/\1/p" | head -n 1; }

rotate_log() {
    test -f "$LOG" || return 0
    size=$(wc -c < "$LOG" 2>/dev/null || echo 0)
    case "$size" in ''|*[!0-9]*) size=0 ;; esac
    if test "$size" -gt 524288; then
        test -f "$LOG.2" && mv "$LOG.2" "$LOG.3" 2>/dev/null || true
        test -f "$LOG.1" && mv "$LOG.1" "$LOG.2" 2>/dev/null || true
        mv "$LOG" "$LOG.1" 2>/dev/null || true
    fi
}
log_event() { rotate_log; printf '%s run_id=%s pid=%s %s\n' "$(date +%s)" "$RUN_ID" "$$" "$1" >> "$LOG"; }

TRANSFER_STARTED=false
ORIGINAL_AUTH=false
ABORT_ALLOWED=true
OFFSET=0
LENGTH=0
PROGRESS=0
HOOK_PID=0
SERVICE_PID=0
STARTED_AT=0
PACKAGE_SHA=
FIRMWARE_SHA=
RECOVERY=not-required
BOARD_STEP=0
C36E_STATUS=0
C36E_INITIAL_STATUS=0
C36E_LAST_STATUS=0
C36E_EVENT_COUNT=0
C36E_DUPLICATE_COUNT=0
C36E_SEEN=false
C350_SENT=false
C357_SENT=false
C5A8_SENT=false
STATE_RESTORED=false
RESULT_TYPE=
SERVICE_RESTART_REQUESTED=false
SERVICE_RESTART_VERIFIED=false
MQTT_ISOLATION_REQUESTED=false
MQTT_ISOLATED=false
BOOT_ID=
RECOVERY_ATTEMPTS=0
RESUME_BASELINE_OFFSET=0
RECOVERY_DEADLINE_AT=0
C5A8_STALL_LAST_OFFSET=0
C5A8_STALL_ELAPSED=0
RECOVERY_ERROR=

BOARD_SUCCESS_REPORTED=false BOARD_SUCCESS_REPORT_STEP=0 TARGET_VERSION_CONFIRMED=false
C36E_CONFLICT=false C36E_LAST_BOARD_STEP=0
COMPLETION_RECOVERY_SCOPE=unvalidated
STORED_HOOK_PID=0 STORED_SERVICE_PID=0 SERVICE_IDENTITY=
MAINBOARD_EVIDENCE=none MAINBOARD_VERSION_SOURCE= DTU_RESTART_ALLOWED=false DTU_OPERATION_RESTORED=false

load_status_state() {
    test -r "$STATUS" || return 0
    v=$(status_number hook_pid); test -n "$v" && HOOK_PID=$v STORED_HOOK_PID=$v
    v=$(status_number service_pid); test -n "$v" && STORED_SERVICE_PID=$v
    v=$(status_string service_identity); test -n "$v" && SERVICE_IDENTITY=$v
    v=$(status_string mainboard_evidence); test -n "$v" && MAINBOARD_EVIDENCE=$v
    v=$(status_string mainboard_version_source); test -n "$v" && MAINBOARD_VERSION_SOURCE=$v
    v=$(status_bool dtu_restart_allowed); test -n "$v" && DTU_RESTART_ALLOWED=$v
    v=$(status_bool dtu_operation_restored); test -n "$v" && DTU_OPERATION_RESTORED=$v
    v=$(status_bool board_success_reported); test -n "$v" && BOARD_SUCCESS_REPORTED=$v
    v=$(status_number board_success_report_step); test -n "$v" && BOARD_SUCCESS_REPORT_STEP=$v
    v=$(status_bool board_success_confirmed); test -n "$v" && BOARD_SUCCESS_CONFIRMED=$v
    v=$(status_bool cleanup_confirmed); test -n "$v" && CLEANUP_CONFIRMED=$v
    v=$(status_bool target_version_confirmed); test -n "$v" && TARGET_VERSION_CONFIRMED=$v
    v=$(status_number started_uptime); test -n "$v" && STARTED_UPTIME=$v
    v=$(status_number started_at); test -n "$v" && STARTED_AT=$v
    v=$(status_number heartbeat_uptime); test -n "$v" && MONO_NOW=$v
    v=$(status_number last_transfer_uptime); test -n "$v" && LAST_TRANSFER_UPTIME=$v
    v=$(status_number last_ota_uptime); test -n "$v" && LAST_OTA_UPTIME=$v
    v=$(status_number completion_started_uptime); test -n "$v" && FINALIZE_SINCE=$v
    v=$(status_number tracing_stop_since_uptime); test -n "$v" && TRACE_SINCE=$v
    v=$(status_number c36e_initial_status); test -n "$v" && C36E_INITIAL_STATUS=$v
    v=$(status_number c36e_duplicate_count); test -n "$v" && C36E_DUPLICATE_COUNT=$v
    v=$(status_string completion_recovery_scope); test -n "$v" && COMPLETION_RECOVERY_SCOPE=$v
    v=$(status_string result_type); test -n "$v" && RESULT_TYPE=$v
    v=$(status_number offset); test -n "$v" && OFFSET=$v
    v=$(status_number length); test -n "$v" && LENGTH=$v
    v=$(status_number progress); test -n "$v" && PROGRESS=$v
    v=$(status_number board_ota_step); test -n "$v" && BOARD_STEP=$v
    v=$(status_number c36e_event_count); test -n "$v" && C36E_EVENT_COUNT=$v
    v=$(status_number c36e_last_status); test -n "$v" && C36E_LAST_STATUS=$v
    v=$(status_number gdb_event_count); test -n "$v" && GDB_EVENT_COUNT=$v
    v=$(status_number last_gdb_uptime); test -n "$v" && LAST_GDB_UPTIME=$v
    v=$(status_bool c36e_conflict); test -n "$v" && C36E_CONFLICT=$v
    v=$(status_bool transfer_started); test -n "$v" && TRANSFER_STARTED=$v
    v=$(status_bool original_service_authoritative); test -n "$v" && ORIGINAL_AUTH=$v
    v=$(status_bool abort_allowed); test -n "$v" && ABORT_ALLOWED=$v
    v=$(status_string recovery); test -n "$v" && RECOVERY=$v
    v=$(status_string package_sha256); test -n "$v" && PACKAGE_SHA=$v
    v=$(status_string firmware_sha256); test -n "$v" && FIRMWARE_SHA=$v
    v=$(status_bool c36e_seen); test -n "$v" && C36E_SEEN=$v
    v=$(status_bool c350_sent); test -n "$v" && C350_SENT=$v
    v=$(status_bool c357_sent); test -n "$v" && C357_SENT=$v
    v=$(status_bool c5a8_sent); test -n "$v" && C5A8_SENT=$v
    v=$(status_bool state_restored); test -n "$v" && STATE_RESTORED=$v
    v=$(status_bool service_restart_requested); test -n "$v" && SERVICE_RESTART_REQUESTED=$v
    v=$(status_bool service_restart_verified); test -n "$v" && SERVICE_RESTART_VERIFIED=$v
    v=$(status_bool mqtt_isolation_requested); test -n "$v" && MQTT_ISOLATION_REQUESTED=$v
    v=$(status_bool mqtt_isolated); test -n "$v" && MQTT_ISOLATED=$v
    v=$(status_string boot_id); test -n "$v" && BOOT_ID=$v
    v=$(status_number recovery_attempts); test -n "$v" && RECOVERY_ATTEMPTS=$v
    v=$(status_number resume_baseline_offset); test -n "$v" && RESUME_BASELINE_OFFSET=$v
    v=$(status_number recovery_deadline_at); test -n "$v" && RECOVERY_DEADLINE_AT=$v
    v=$(sed -n 's/.*"c36e_status":\([0-9][0-9]*\).*/\1/p' "$STATUS" 2>/dev/null | head -n 1)
    test -n "$v" && C36E_STATUS=$v
}

write_status() {
    state=$1 phase=$2 terminal=$3 reason=$4 detail=$5
    now=$(date +%s)
    test "$STARTED_AT" != 0 || STARTED_AT=$now
    tmp=$STATUS.tmp.$$
    case "$SERVICE_PID" in ''|*[!0-9]*) SERVICE_PID=0 ;; esac
    # classify refreshes evidence of a stopped run: never invent an identity
    # for the run's service from whatever process now owns that PID.
    if test "${IDENTITY_FROZEN:-false}" != true; then
        case "$SERVICE_IDENTITY" in "$SERVICE_PID":*) ;; *) SERVICE_IDENTITY=$(process_identity "$SERVICE_PID") ;; esac
    fi
    printf '{"schema":"%s","run_id":"%s","state":"%s","phase":"%s","terminal":%s,"progress":%s,"offset":%s,"length":%s,"transfer_started":%s,"original_service_authoritative":%s,"abort_allowed":%s,"recovery":"%s","recovery_attempts":%s,"resume_baseline_offset":%s,"recovery_deadline_at":%s,"reason":"%s","detail":"%s","result_type":"%s","runner_pid":%s,"hook_pid":%s,"service_pid":%s,"started_at":%s,"last_activity_at":%s,"updated_at":%s,"package_sha256":"%s","firmware_sha256":"%s","board_ota_step":%s,"c36e_seen":%s,"c36e_status":%s,"c36e_initial_status":%s,"c36e_last_status":%s,"c36e_event_count":%s,"c36e_duplicate_count":%s,"c350_sent":%s,"c357_sent":%s,"c5a8_sent":%s,"state_restored":%s,"service_restart_requested":%s,"service_restart_verified":%s,"mqtt_isolation_requested":%s,"mqtt_isolated":%s,"boot_id":"%s","heartbeat_uptime":%s,"last_transfer_uptime":%s,"last_ota_uptime":%s,"last_gdb_uptime":%s,"completion_started_uptime":%s,"tracing_stop_since_uptime":%s,"board_success_confirmed":%s,"cleanup_confirmed":%s,"board_success_reported":%s,"board_success_report_step":%s,"target_version_confirmed":%s,"c36e_conflict":%s,"target_version_source":"%s","started_uptime":%s,"gdb_event_count":%s,"completion_recovery_scope":"%s","display_evidence_only_supported":true,"service_identity":"%s","mainboard_evidence":"%s","mainboard_version_source":"%s","dtu_restart_allowed":%s,"dtu_operation_restored":%s}\n' \
        "$SCHEMA" "$RUN_ID" "$state" "$phase" "$terminal" "$PROGRESS" "$OFFSET" "$LENGTH" \
        "$TRANSFER_STARTED" "$ORIGINAL_AUTH" "$ABORT_ALLOWED" "$RECOVERY" "$RECOVERY_ATTEMPTS" "$RESUME_BASELINE_OFFSET" "$RECOVERY_DEADLINE_AT" \
        "$(json_escape "$reason")" "$(json_escape "$detail")" "$RESULT_TYPE" "$$" "$HOOK_PID" "$SERVICE_PID" \
        "$STARTED_AT" "$now" "$now" "$PACKAGE_SHA" "$FIRMWARE_SHA" "$BOARD_STEP" "$C36E_SEEN" "$C36E_STATUS" \
        "$C36E_INITIAL_STATUS" "$C36E_LAST_STATUS" "$C36E_EVENT_COUNT" "$C36E_DUPLICATE_COUNT" "$C350_SENT" "$C357_SENT" "$C5A8_SENT" "$STATE_RESTORED" \
        "$SERVICE_RESTART_REQUESTED" "$SERVICE_RESTART_VERIFIED" "$MQTT_ISOLATION_REQUESTED" "$MQTT_ISOLATED" \
        "$(json_escape "$BOOT_ID")" "${MONO_NOW:-0}" "${LAST_TRANSFER_UPTIME:-0}" "${LAST_OTA_UPTIME:-0}" "${LAST_GDB_UPTIME:-0}" "${FINALIZE_SINCE:-0}" "${TRACE_SINCE:-0}" "${BOARD_SUCCESS_CONFIRMED:-false}" "${CLEANUP_CONFIRMED:-false}" "${BOARD_SUCCESS_REPORTED:-false}" "${BOARD_SUCCESS_REPORT_STEP:-0}" "${TARGET_VERSION_CONFIRMED:-false}" "${C36E_CONFLICT:-false}" "${TARGET_VERSION_SOURCE:-}" "${STARTED_UPTIME:-0}" "${GDB_EVENT_COUNT:-0}" "$COMPLETION_RECOVERY_SCOPE" "$SERVICE_IDENTITY" "$MAINBOARD_EVIDENCE" "$MAINBOARD_VERSION_SOURCE" "$DTU_RESTART_ALLOWED" "$DTU_OPERATION_RESTORED" > "$tmp" || return 1
    mv "$tmp" "$STATUS" || return 1
}

persistence_failure() {
    RECOVERY=required ABORT_ALLOWED=false
    printf '%s\n' "$(date +%s) status persistence failed; retaining lock and HTTP" >> "$LOG" 2>/dev/null || true
    touch "$RUN_DIR/status-persistence-failed" 2>/dev/null || true
    exit 111
}

must_write_status() {
    write_status "$@" || persistence_failure
}

terminal_result() {
    RESULT_TYPE=$1 state=$2 phase=$3 rc=$4 reason=$5 detail=$6
    assess_mainboard_evidence 2>/dev/null || true
    must_write_status "$state" "$phase" true "$reason" "$detail"
    cp "$STATUS" "$RESULT.tmp.$$" 2>/dev/null && mv "$RESULT.tmp.$$" "$RESULT" 2>/dev/null || persistence_failure
    log_event "terminal result=$RESULT_TYPE phase=$phase reason=$reason"
    release_lock
    stop_http
    exit "$rc"
}

guarded_result() {
    RESULT_TYPE=$1 phase=$2 rc=$3 reason=$4 detail=$5
    RECOVERY=required ABORT_ALLOWED=false
    assess_mainboard_evidence 2>/dev/null || true
    must_write_status running "$phase" false "$reason" "$detail"
    log_event "guarded result=$RESULT_TYPE phase=$phase reason=$reason; lock and HTTP retained"
    exit "$rc"
}

runner_identity() {
    pid=$1 expected_run=$2
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    test -r "/proc/$pid/cmdline" || return 1
    cmd=$(tr '\000' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
    case "$cmd" in *dtu_ota_supervisor.sh*" run $expected_run"*) return 0 ;; *) return 1 ;; esac
}

release_lock() {
    test -d "$LOCK" || return 0
    owner=$(cat "$LOCK/run_id" 2>/dev/null || true)
    owner_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
    if test "$owner" = "$RUN_ID" && test "$owner_pid" = "$$"; then
        rm -f "$LOCK/run_id" "$LOCK/pid" "$LOCK/started_at"
        rmdir "$LOCK" 2>/dev/null || true
    fi
}

reboot_reservation_active() {
    # Same rule as updater/common/dtu_reboot.py RESERVATION_PROBE: blocks while
    # the reserving shell lives in this boot, or while its owner record is
    # missing/malformed (fail closed). Stale reservations do not block a start
    # and are never deleted here.
    rr_lock=/tmp/foxair-dtu-reboot.lock
    test -e "$rr_lock" || return 1
    rr_owner= rr_boot= rr_extra=
    read -r rr_owner rr_boot rr_extra 2>/dev/null < "$rr_lock/owner" || return 0
    test -n "$rr_owner" && test -n "$rr_boot" && test -z "$rr_extra" || return 0
    test "$rr_boot" = "$(boot_fingerprint)" || return 1
    test "$(process_identity "${rr_owner%%:*}")" = "$rr_owner"
}

acquire_lock() {
    if ! mkdir "$LOCK" 2>/dev/null; then
        owner=$(cat "$LOCK/run_id" 2>/dev/null || true)
        owner_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
        runner_identity "$owner_pid" "$owner" && return 20
        return 21
    fi
    if reboot_reservation_active; then
        rmdir "$LOCK" 2>/dev/null || true
        return 24
    fi
    printf '%s\n' "$RUN_ID" > "$LOCK/run_id" || return 22
    printf '%s\n' "$$" > "$LOCK/pid" || return 22
    date +%s > "$LOCK/started_at" || return 22
}

boot_fingerprint() {
    value=$(tr -d '\r\n ' < /proc/sys/kernel/random/boot_id 2>/dev/null || true)
    test -n "$value" || value=$(awk '/^btime / {print "btime-" $2}' /proc/stat 2>/dev/null | head -n 1)
    test -n "$value" || value=$(awk '{print "pid1-" $22}' /proc/1/stat 2>/dev/null)
    printf '%s\n' "$value"
}

log_completion_checks() {
    # Issue #71: one bounded line with every input of the success boundary,
    # recorded immediately before the decision. Read-only; changes nothing.
    exit_proof=$(head -n 1 "$HOOK_STATUS.exit" 2>/dev/null | tr -cd '0-9 ')
    markers=
    for marker in run.active gdb.pid gdbserver.pid; do
        test -e "$HOOK_RUNTIME/$marker" && markers="$markers,$marker"
    done
    if mqtt_guard_active; then mqtt_guard=1; else mqtt_guard=0; fi
    log_event "completion-checks hook_pid=$HOOK_PID wait_rc=$HOOK_EXIT_RC exit_proof=[${exit_proof:-none}] service_pid=$SERVICE_PID finished_pid=$finished_pid identity=$SERVICE_IDENTITY current_identity=$(process_identity "$SERVICE_PID") state_tracer=[$service_state] detached=$detached markers=[${markers#,}] mqtt_guard=$mqtt_guard recovery_attempts=$RECOVERY_ATTEMPTS"
}

mqtt_guard_active() {
    iptables -S OUTPUT 2>/dev/null | grep -q -- '-o rmnet_data0 .*--dport 1883 .*DROP' || return 1
    iptables -S INPUT 2>/dev/null | grep -q -- '-i rmnet_data0 .*--sport 1883 .*DROP'
}

read_process_u8() {
    pid=$1 addr=$2
    value=$(dd if="/proc/$pid/mem" bs=1 skip="$addr" count=1 2>/dev/null | od -An -tu1 2>/dev/null | tr -d ' \r\n')
    case "$value" in ''|*[!0-9]*) return 1 ;; esac
    printf '%s\n' "$value"
}

read_process_u32() {
    pid=$1 addr=$2
    value=$(dd if="/proc/$pid/mem" bs=1 skip="$addr" count=4 2>/dev/null | od -An -tu4 2>/dev/null | tr -d ' \r\n')
    case "$value" in ''|*[!0-9]*) return 1 ;; esac
    printf '%s\n' "$value"
}

service_local_state() {
    pid=$1
    run_step=$(read_process_u8 "$pid" "$DTU_RUN_STEP_ADDR") || return 1
    dtu_sta=$(read_process_u8 "$pid" "$DTU_STA_ADDR") || return 1
    board_step=$(read_process_u8 "$pid" "$BOARD_OTA_STEP_ADDR") || return 1
    uart_flag=$(read_process_u8 "$pid" "$UART_SEND_FLAG_ADDR") || return 1
    printf '%s %s %s %s\n' "$run_step" "$dtu_sta" "$board_step" "$uart_flag"
}

wait_for_service_ready() {
    timeout=${1:-$SERVICE_READY_TIMEOUT}
    confirm_delay=${2:-$SERVICE_READY_CONFIRM_DELAY}
    elapsed=0
    stable=0
    while test "$elapsed" -lt "$timeout"; do
        current=$(single_service_pid) || return 2
        test "$current" = "$SERVICE_PID" || return 2
        test "$(awk '/^TracerPid:/ {print $2}' /proc/$current/status 2>/dev/null)" = 0 || return 2
        state=$(service_local_state "$current") || return 3
        set -- $state
        run_step=$1
        dtu_sta=$2
        board_step=$3
        uart_flag=$4
        if test "$run_step" = 11 && test "$dtu_sta" = 4 && test "$board_step" = 12 && test "$uart_flag" = 0 &&
           service_idle_flags_ok "$current" &&
           { test "$REQUIRE_MQTT_READY" != true || test -f /data/phnixIot4G.tls-lab || service_mqtt_connected "$current"; }; then
            stable=$((stable + 1))
            if test "$stable" -ge 2; then
                return 0
            fi
            sleep "$confirm_delay"
            elapsed=$((elapsed + confirm_delay))
        else
            stable=0
            sleep 2
            elapsed=$((elapsed + 2))
        fi
    done
    return 1
}

restore_original_confirmed() {
    restore_status=$1
    rm -f "$restore_status"
    "$SHELL_BIN" "$HOOK" restore-original --status "$restore_status" >> "$HOOK_LOG" 2>&1 || return 1
    restore_phase=$(sed -n 's/.*"phase":"\([^"]*\)".*/\1/p' "$restore_status" 2>/dev/null | head -n 1)
    restore_terminal=$(sed -n 's/.*"terminal":\(true\|false\).*/\1/p' "$restore_status" 2>/dev/null | head -n 1)
    restore_required=$(sed -n 's/.*"recovery_required":\(true\|false\).*/\1/p' "$restore_status" 2>/dev/null | head -n 1)
    test "$restore_phase" = original-restored && test "$restore_terminal" = true && test "$restore_required" = false
}

upper_hash() { "$1" "$2" 2>/dev/null | awk '{print toupper($1)}'; }
valid_hash() { case "$1" in *[!0-9A-F]*|'') return 1 ;; esac; test "${#1}" = "$2"; }

service_pids() {
    found=
    for pid in $(pidof phnixIot4G 2>/dev/null || true); do
        case "$pid" in ''|*[!0-9]*) continue ;; esac
        cmd=$(tr '\000' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
        test "$(awk '{print $3}' "/proc/$pid/stat" 2>/dev/null || true)" = Z && continue
        case "$cmd" in *phnixIot4G*) found="$found $pid" ;; esac
    done
    if test -z "$found" && test -f /data/phnixIot4G.tls-lab; then
        for proc in /proc/[0-9]*; do
            exe=$(readlink "$proc/exe" 2>/dev/null || true)
            cmd=$(tr '\000' ' ' < "$proc/cmdline" 2>/dev/null || true)
            case "$exe:$cmd" in *qemu-arm-static:*phnixIot4G.tls-lab*) found="$found $(basename "$proc")" ;; esac
        done
    fi
    printf '%s\n' "$found" | awk '{$1=$1; print}'
}

single_service_pid() {
    pids=$(service_pids)
    count=$(printf '%s\n' "$pids" | awk '{print NF}')
    test "$count" = 1 || return 1
    printf '%s\n' "$pids"
}

process_live_non_zombie() {
    pid=$1
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    state=$(awk '/^State:/ {print $2}' "/proc/$pid/status" 2>/dev/null || true)
    test "$state" != Z
}

load_package() {
    test -r "$PACKAGE" || return 30
    test -r "$PACKAGE_SHA_FILE" || return 31
    expected=$(tr -d '\r\n ' < "$PACKAGE_SHA_FILE" | tr 'a-f' 'A-F')
    actual=$(sha256sum "$PACKAGE" 2>/dev/null | awk '{print toupper($1)}')
    valid_hash "$expected" 64 || return 32
    test "$actual" = "$expected" || return 33
    PACKAGE_SHA=$actual
    test "$(json_string schema)" = "$PACKAGE_SCHEMA" || return 34
    test "$(json_string run_id)" = "$RUN_ID" || return 35
    test "$(json_string firmware_file)" = firmware.bin || return 36
    test "$(json_string hook_file)" = runtime_hook || return 37
    test "$(json_string runner_file)" = dtu_ota_supervisor.sh || return 38
    test "$(json_string target_ssid)" = 0063 || return 39
    test "$(json_string image_base)" = 0x08050000 || return 40
    test "$(json_string publish_allowlist)" = 0023,0053,0083 || return 41
    MODE=$(json_string mode); case "$MODE" in full|same-version) ;; *) return 42 ;; esac
    RESTART_SERVICE=$(json_bool restart_service_before_update); case "$RESTART_SERVICE" in true|false) ;; *) return 43 ;; esac
    ISOLATE_MQTT=$(json_bool isolate_mqtt); case "$ISOLATE_MQTT" in true|false) ;; *) return 44 ;; esac
    FIRMWARE_SIZE=$(json_number firmware_size); case "$FIRMWARE_SIZE" in ''|*[!0-9]*) return 45 ;; esac
    MARGIN=$(json_number minimum_free_margin_bytes); case "$MARGIN" in ''|*[!0-9]*) return 46 ;; esac
    FIRMWARE_MD5=$(json_string firmware_md5); FIRMWARE_SHA=$(json_string firmware_sha256)
    HOOK_SHA=$(json_string hook_sha256); COMMAND_SHA=$(json_string command_sha256); RUNNER_SHA=$(json_string runner_sha256)
    EXPECTED_SERVICE=$(json_string expected_service_sha256); EXPECTED_BUILD=$(json_string expected_service_build_id)
    valid_hash "$FIRMWARE_MD5" 32 || return 47
    valid_hash "$FIRMWARE_SHA" 64 || return 48
    valid_hash "$HOOK_SHA" 64 || return 49
    valid_hash "$COMMAND_SHA" 64 || return 50
    valid_hash "$RUNNER_SHA" 64 || return 51
    valid_hash "$EXPECTED_SERVICE" 64 || return 52
    test "$EXPECTED_SERVICE" = "$EXPECTED_SERVICE_FIXED" || return 53
    test "$EXPECTED_BUILD" = "$EXPECTED_BUILD_FIXED" || return 54
    test -r "$FIRMWARE" && test -r "$HOOK" && test -r "$COMMAND" || return 55
    test "$(wc -c < "$FIRMWARE" 2>/dev/null)" = "$FIRMWARE_SIZE" || return 56
    test "$(md5sum "$FIRMWARE" 2>/dev/null | awk '{print toupper($1)}')" = "$FIRMWARE_MD5" || return 57
    test "$(sha256sum "$FIRMWARE" 2>/dev/null | awk '{print toupper($1)}')" = "$FIRMWARE_SHA" || return 58
    # LAB-ONLY mini test image (devtools/issue71_lab_mini_firmware.py): never
    # on a real DTU. Fail closed before any service, hook or OTA action.
    if grep -q FOXAIR-LAB-ONLY-TEST-IMAGE "$FIRMWARE" 2>/dev/null; then
        test -f /data/phnixIot4G.tls-lab || return 77
    fi
    test "$(sha256sum "$HOOK" 2>/dev/null | awk '{print toupper($1)}')" = "$HOOK_SHA" || return 59
    test "$(sha256sum "$COMMAND" 2>/dev/null | awk '{print toupper($1)}')" = "$COMMAND_SHA" || return 60
    test "$(sha256sum "$0" 2>/dev/null | awk '{print toupper($1)}')" = "$RUNNER_SHA" || return 61
    grep -q "$EXPECTED_BUILD" "$HOOK" 2>/dev/null || return 62
    test -x "$SERVICE" || return 63
    test "$(sha256sum "$SERVICE" 2>/dev/null | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE" || return 64
    SERVICE_PID=$(single_service_pid) || return 65
    case "$SERVICE_PID" in ''|*[!0-9]*) return 65 ;; esac
    test "$(awk '/^TracerPid:/ {print $2}' /proc/$SERVICE_PID/status 2>/dev/null)" = 0 || return 66
    wd_count=$(ps | awk '$4 == "{helloworld}" {n++} END {print n+0}')
    test "$wd_count" -ge 1 || { test -f /data/phnixIot4G.tls-lab && wd_count=2; }
    test "$wd_count" -ge 1 || return 67
    test -x /usr/bin/gdb || return 68
    test -x /usr/bin/gdbserver || test -f /data/phnixIot4G.tls-lab || return 68
    busybox --list 2>/dev/null | grep -qx httpd || return 69
    test -r /data/phnixIot_device_OTA_INFO && test -w /data/phnixIot_device_OTA_INFO || return 70
    # Markers left by an aborted hook are archived only when provably stale
    # (no debugger, no hook script, service untraced); otherwise code 72.
    if hook_runtime_markers_present; then
        hook_runtime_stale "$SERVICE_PID" && archive_stale_hook_runtime || return 72
    fi
    readiness_preflight || return $?
    free_k=$(df -k "$RUN_DIR" 2>/dev/null | awk 'NR==2 {print $4}')
    case "$free_k" in ''|*[!0-9]*) return 73 ;; esac
    required=$((FIRMWARE_SIZE * 2 + MARGIN))
    test $((free_k * 1024)) -ge "$required" || return 74
    return 0
}

preflight_action() {
    if reboot_reservation_active; then
        echo "ERROR: DTU reboot reservation blocks prepare" >&2
        exit 24
    fi
    if test -d "$LOCK"; then
        owner=$(cat "$LOCK/run_id" 2>/dev/null || true)
        owner_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
        if runner_identity "$owner_pid" "$owner" || test -f "$RUNS/$owner/status-persistence-failed"; then
            echo "ERROR: active run $owner blocks prepare" >&2
            exit 20
        fi
        echo "ERROR: stale or ambiguous active lock blocks prepare" >&2
        exit 21
    fi
    mkdir -p "$RUN_DIR" "$PAYLOAD" "$RUN_DIR/state" || exit 3
    load_package; rc=$?
    if test "$rc" != 0; then
        RECOVERY=not-required RESULT_TYPE=failed
        must_write_status failed package-preflight true package_validation_failed "DTU package validation failed with code $rc before any service or OTA action."
        cp "$STATUS" "$RESULT" 2>/dev/null || persistence_failure
        exit "$rc"
    fi
    printf '%s\n' "$RUN_ID" > "$BASE/last_run_id.tmp.$$" && mv "$BASE/last_run_id.tmp.$$" "$BASE/last_run_id"
    chmod 700 "$HOOK" "$0" 2>/dev/null || exit 75
    SERVICE_RESTART_REQUESTED=$RESTART_SERVICE
    MQTT_ISOLATION_REQUESTED=$ISOLATE_MQTT
    BOOT_ID=$(boot_fingerprint)
    must_write_status prepared dry-run-complete false "" "Package, hashes, storage, service build and prerequisites verified locally on the DTU; no GDB attach or OTA action occurred."
}

restart_service() {
    old_pids=$(service_pids)
    log_event "controlled restart begin old_pids=$old_pids watchdog_pids=$(ps | awk '$4 == "{helloworld}" {print $1}' | tr '\n' ' ')"
    test -n "$old_pids" || { log_event "controlled restart: no original process"; return 1; }
    for old in $old_pids; do
        exe=$(readlink "/proc/$old/exe" 2>/dev/null || true)
        cmd=$(tr '\000' ' ' < "/proc/$old/cmdline" 2>/dev/null || true)
        case "$exe:$cmd" in *phnixIot4G*) ;; *) return 1 ;; esac
    done
    for old in $old_pids; do kill -TERM "$old" 2>/dev/null || return 1; done
    count=0
    stable_pid=
    stable_count=0
    last_snapshot=
    while test "$count" -lt "$SERVICE_RESTART_TIMEOUT"; do
        sleep 1
        current=$(service_pids)
        current_count=$(printf '%s\n' "$current" | awk '{print NF}')
        old_alive=false
        for old in $old_pids; do test -d "/proc/$old" && old_alive=true; done
        snapshot="pids=$current old_alive=$old_alive"
        if test "$snapshot" != "$last_snapshot"; then
            log_event "controlled restart observation $count sec $snapshot"
            last_snapshot=$snapshot
        fi

        # On real DTUs the watchdog can start the replacement process before
        # the old PID has fully disappeared.  Multiple PIDs are therefore a
        # tolerated transient state, never a successful terminal state.
        if test "$current_count" = 1; then
            new=$current
            is_old=false
            for old in $old_pids; do test "$new" = "$old" && is_old=true; done
            if test "$is_old" = false && test "$old_alive" = false; then
                if test "$stable_pid" = "$new"; then stable_count=$((stable_count + 1)); else stable_pid=$new; stable_count=1; fi
                if test "$stable_count" -ge 10; then
                    test "$(awk '/^TracerPid:/ {print $2}' /proc/$new/status 2>/dev/null)" = 0 || return 3
                    for proc in /proc/[0-9]*; do
                        dbg=$(tr '\000' ' ' < "$proc/cmdline" 2>/dev/null || true)
                        case "$dbg" in *gdbserver*|*'/gdb '*|*' gdb '*) return 4 ;; esac
                    done
                    SERVICE_PID=$new
                    log_event "controlled restart verified new_pid=$SERVICE_PID stable_count=$stable_count"
                    return 0
                fi
            else
                stable_pid=
                stable_count=0
            fi
        else
            stable_pid=
            stable_count=0
        fi
        count=$((count + 1))
    done
    log_event "controlled restart timeout at $count sec last=$last_snapshot"
    return 1
}


start_service_direct() {
    test -z "$(service_pids)" || return 1
    log_event "update service crashed; starting /data/phnixIot4G directly"
    (cd /data || exit 1; exec ./phnixIot4G) >> "$RUN_DIR/phnix-resume-service.log" 2>&1 &

    # Do not involve the paused helloworld watchdogs. Allow the original
    # service a short startup window instead of requiring an arbitrary fixed
    # three-second boundary.
    elapsed=0
    stable_pid=
    stable_count=0
    while test "$elapsed" -lt 30; do
        sleep 1
        elapsed=$((elapsed + 1))
        current=$(service_pids)
        count=$(printf '%s\n' "$current" | awk '{print NF}')
        if test "$count" = 1; then
            tracer=$(awk '/^TracerPid:/ {print $2}' "/proc/$current/status" 2>/dev/null || true)
            test "$tracer" = 0 || return 1
            if test "$stable_pid" = "$current"; then
                stable_count=$((stable_count + 1))
            else
                stable_pid=$current
                stable_count=1
            fi
            if test "$stable_count" -ge 3; then
                SERVICE_PID=$current
                log_event "phnixIot4G restarted successfully pid=$SERVICE_PID"
                return 0
            fi
        else
            stable_pid=
            stable_count=0
        fi
    done
    return 1
}

start_resume_hook() {
    test -f "$HOOK_STATUS" && cp "$HOOK_STATUS" "$RUN_DIR/hook-status.pre-recovery-$RECOVERY_ATTEMPTS.json" 2>/dev/null || true
    rm -f "$HOOK_STATUS" "$HOOK_STATUS.exit"
    "$SHELL_BIN" "$HOOK" resume --build-id "$EXPECTED_BUILD" --status "$HOOK_STATUS" --allow-publish 0023,0053,0083 >> "$HOOK_LOG" 2>&1 &
    HOOK_PID=$!
    # Issue #71: an exit status belongs to exactly one hook process. The lost
    # hook's status (recorded by the packaged hook-exit branch) must never be
    # read as the resume hook's result at the success boundary.
    HOOK_EXIT_RC=
    printf '%s\n' "$HOOK_PID" > "$RUN_DIR/hook.pid"
    sleep 2
    kill -0 "$HOOK_PID" 2>/dev/null
}

recover_after_transfer_stall() {
    refresh_progress
    RECOVERY_ERROR=

    # Fail closed before deliberately stopping the original service.  The
    # persisted PHNIX resume state must already describe a real partial transfer
    # and an automatic recovery slot must still be available.
    test -r /cache/phnixIot_device_OTA || { RECOVERY_ERROR="Cached PHNIX firmware is missing."; return 1; }
    test -r /data/phnixIot_device_OTA_INFO && test "$(wc -c < /data/phnixIot_device_OTA_INFO 2>/dev/null)" = 220 || {
        RECOVERY_ERROR="Persistent OTA_INFO is unavailable."
        return 1
    }
    test "$LENGTH" -gt 0 && test "$OFFSET" -lt "$LENGTH" || {
        RECOVERY_ERROR="No partial OTA transfer is available for stalled-transfer recovery."
        return 1
    }
    test "$RECOVERY_ATTEMPTS" -lt "$RECOVERY_MAX_ATTEMPTS" || {
        RECOVERY_ERROR="Automatic resume limit reached."
        return 1
    }

    SERVICE_PID=$(single_service_pid) || {
        RECOVERY_ERROR="Service state is ambiguous during stalled-transfer recovery."
        return 1
    }
    case "$SERVICE_PID" in ''|*[!0-9]*)
        RECOVERY_ERROR="Service PID is invalid during stalled-transfer recovery."
        return 1
        ;;
    esac

    log_event "C5A8 transfer stalled offset=$OFFSET length=$LENGTH for ${C5A8_STALL_TIMEOUT}s; forcing tested crash-resume path"
    must_write_status running recovery-service-restart false transfer_stalled "No confirmed C5A8 offset progress for 20 minutes. Restarting phnixIot4G through the existing persistent resume path; watchdogs remain paused."

    # Use an abrupt stop deliberately: the proven crash-resume path relies on
    # the already persisted OTA_INFO offset.  A graceful service shutdown could
    # execute unrelated PHNIX cleanup code and mutate that state.
    kill -KILL "$SERVICE_PID" 2>/dev/null || {
        RECOVERY_ERROR="Stalled phnixIot4G could not be stopped."
        return 1
    }

    elapsed=0
    while test "$elapsed" -lt 10; do
        test -z "$(service_pids)" && break
        sleep 1
        elapsed=$((elapsed + 1))
    done
    test -z "$(service_pids)" || {
        RECOVERY_ERROR="Stalled phnixIot4G did not exit."
        return 1
    }

    # The runtime hook normally exits as soon as its traced target disappears.
    # If it needs longer, terminate only our own helper; its post-C5A8 cleanup
    # intentionally keeps watchdogs paused and persistent OTA state untouched.
    elapsed=0
    while process_live_non_zombie "$HOOK_PID" && test "$elapsed" -lt 10; do
        sleep 1
        elapsed=$((elapsed + 1))
    done
    if process_live_non_zombie "$HOOK_PID"; then
        kill -TERM "$HOOK_PID" 2>/dev/null || true
        sleep 1
    fi
    process_live_non_zombie "$HOOK_PID" && {
        RECOVERY_ERROR="Runtime hook did not stop after stalled service restart."
        return 1
    }

    recover_after_hook_loss
}

recover_after_hook_loss() {
    refresh_progress
    RECOVERY_ERROR=
    test -r /cache/phnixIot_device_OTA || { RECOVERY_ERROR="Cached PHNIX firmware is missing."; return 1; }
    test -r /data/phnixIot_device_OTA_INFO && test "$(wc -c < /data/phnixIot_device_OTA_INFO 2>/dev/null)" = 220 || {
        RECOVERY_ERROR="Persistent OTA_INFO is unavailable."
        return 1
    }
    test "$LENGTH" -gt 0 && test "$OFFSET" -lt "$LENGTH" || {
        RECOVERY_ERROR="No partial OTA transfer is available for resume."
        return 1
    }
    test "$RECOVERY_ATTEMPTS" -lt "$RECOVERY_MAX_ATTEMPTS" || {
        RECOVERY_ERROR="Automatic resume limit reached."
        return 1
    }

    RECOVERY_ATTEMPTS=$((RECOVERY_ATTEMPTS + 1))
    RESUME_BASELINE_OFFSET=$OFFSET
    RECOVERY=attempting
    current=$(service_pids)
    if test -z "$current"; then
        must_write_status running recovery-service-restart false "" "Update service crashed. Restarting phnixIot4G directly; watchdogs remain paused."
        start_service_direct || { RECOVERY_ERROR="phnixIot4G could not be restarted."; return 1; }
    else
        SERVICE_PID=$(single_service_pid) || { RECOVERY_ERROR="Service state is ambiguous."; return 1; }
        test "$(awk '/^TracerPid:/ {print $2}' "/proc/$SERVICE_PID/status" 2>/dev/null)" = 0 || {
            RECOVERY_ERROR="Live phnixIot4G is traced by another process."
            return 1
        }
    fi

    must_write_status running recovery-hook-attach false "" "Reattaching update monitoring without changing OTA state."
    start_resume_hook || { RECOVERY_ERROR="Resume monitoring could not be attached."; return 1; }
    log_event "resume monitoring attached pid=$SERVICE_PID baseline_offset=$RESUME_BASELINE_OFFSET"
    RECOVERY_DEADLINE_AT=$(( $(date +%s) + RECOVERY_RESUME_TIMEOUT ))
    log_event "mainboard resume can take roughly 15 minutes after an interrupted V3.4 transfer; safety timeout is 20 minutes"
    elapsed=0
    while test "$elapsed" -lt "$RECOVERY_RESUME_TIMEOUT"; do
        sleep 2
        elapsed=$((elapsed + 2))
        refresh_progress
        if test "$OFFSET" -gt "$RESUME_BASELINE_OFFSET"; then
            RECOVERY=completed
            must_write_status running recovery-resumed false "" "Persisted firmware offset is advancing again."
            log_event "resume confirmed baseline=$RESUME_BASELINE_OFFSET offset=$OFFSET"
            return 0
        fi
        HOOK_SNAPSHOT=$(cat "$HOOK_STATUS" 2>/dev/null || true)
        if test "$(hook_bool terminal)" = true; then
            RECOVERY=completed
            return 0
        fi
        kill -0 "$HOOK_PID" 2>/dev/null || { RECOVERY_ERROR="Resume monitoring ended before progress."; return 1; }
        remaining=$(( (RECOVERY_RESUME_TIMEOUT - elapsed + 59) / 60 ))
        test "$elapsed" = 2 || test $((elapsed % 60)) != 0 || log_event "waiting for mainboard resume; about $remaining minute(s) remain"
        must_write_status running recovery-wait-mainboard false "" "Update service is running. After an interrupted V3.4 transfer the mainboard may need roughly 15 minutes before requesting resume; safety timeout is 20 minutes (about $remaining minute(s) remaining)."
    done
    RECOVERY_ERROR="Mainboard resume timed out."
    return 1
}

start_http() {
    # A safely finished legacy host-driven run can leave only its localhost
    # staging server behind. No hook marker is present at this point (checked
    # by load_package), so remove only that exact, non-authoritative process.
    for proc in /proc/[0-9]*; do
        cmd=$(tr '\000' ' ' < "$proc/cmdline" 2>/dev/null || true)
        case "$cmd" in *"busybox httpd -p 127.0.0.1:8081 -h /data/phnix_local_ota"*)
            kill -TERM "$(basename "$proc")" 2>/dev/null || true ;;
        esac
    done
    busybox httpd -p 127.0.0.1:8081 -h "$PAYLOAD" || return 1
    curl -fsS http://127.0.0.1:8081/firmware.bin 2>/dev/null | md5sum | awk '{print toupper($1)}' > "$RUN_DIR/served.md5"
    test "$(cat "$RUN_DIR/served.md5" 2>/dev/null)" = "$FIRMWARE_MD5"
}

stop_http() {
    for proc in /proc/[0-9]*; do
        cmd=$(tr '\000' ' ' < "$proc/cmdline" 2>/dev/null || true)
        case "$cmd" in *"busybox httpd -p 127.0.0.1:8081"*"-h $PAYLOAD"*)
            kill -TERM "$(basename "$proc")" 2>/dev/null || true ;;
        esac
    done
}

uptime_seconds() {
    awk '{split($1,t,"."); print t[1]; exit}' /proc/uptime
}

completion_recovery_enabled() {
    # QEMU-only gate for the AUTOMATIC detach after a tracing stall and the
    # experimental C544 GDB version probe. A marker alone must not enable
    # physical hardware. Manual, user-requested actions do not use this gate.
    test -f /data/phnixIot4G.tls-lab || return 1
    candidate=$(single_service_pid) || return 1
    command=$(tr '\000' ' ' < "/proc/$candidate/cmdline" 2>/dev/null)
    case "$command" in *qemu-arm*phnixIot4G.tls-lab*) return 0 ;; *) return 1 ;; esac
}

completion_board_ready() {
    test "$BOARD_SUCCESS_REPORTED" = true &&
    test "$BOARD_STEP" = 12 &&
    test "$C36E_LAST_STATUS" = 5 &&
    test "$C36E_CONFLICT" = false &&
    test "$C5A8_SENT" = true && test "$OFFSET" -gt 0 &&
    test "$LENGTH" = "$(json_number firmware_size)" &&
    test "$LENGTH" -gt 0 && test "$OFFSET" -lt "$((LENGTH + 168))" &&
    test "$((LENGTH - OFFSET))" -lt 168
    # OTA_INFO can retain the final block's START offset. C36E5 and live
    # step 12 prove completion; a missing final offset increment is not a gap.

}

version_evidence() {
    current_boot=$(boot_fingerprint)
    TARGET_VERSION_CONFIRMED=false
    TARGET_VERSION_SOURCE=
    expected_wire=$(json_string wire_version)
    expected_code=$(json_string software_code)
    test -n "$expected_wire" && test -n "$expected_code" || return 1
    if display_target_confirmed; then
        TARGET_VERSION_CONFIRMED=true TARGET_VERSION_SOURCE=display
    fi
    if ram_source=$(ram_target_identity); then
        TARGET_VERSION_CONFIRMED=true TARGET_VERSION_SOURCE=$ram_source
    fi
    INLINE_VERSION_CURRENT=false
    version_conflict=false
    version_payloads=
    # A new C544 handler invocation in the EXISTING session is preferable to
    # a second attach. This optional capture remains strictly QEMU-only.
    if test -r "$HOOK_STATUS.lab-c544.context" && completion_recovery_enabled; then
        read -r captured_boot captured_package captured_uptime extra < "$HOOK_STATUS.lab-c544.context"
        now=$(uptime_seconds)
        case "$captured_uptime:$now" in *[!0-9:]*|:*|*:) captured_uptime=0 ;; esac
        if test -z "$extra" && test "$captured_boot" = "$current_boot" &&
           test "$captured_package" = "$(tr -d ' \r\n' < "$PACKAGE_SHA_FILE")" &&
           test -n "$captured_package" && test "$captured_uptime" -gt 0 && test "$STARTED_UPTIME" -gt 0 &&
           test "$captured_uptime" -ge "$STARTED_UPTIME" && test "$captured_uptime" -le "$now"; then
            version_payloads="$HOOK_STATUS.lab-c544"
        fi
    fi
    if test -r "$RUN_DIR/version-probe.boot" &&
       test "$(cat "$RUN_DIR/version-probe.boot")" = "$current_boot" &&
       test -r "$RUN_DIR/version-probe.json.c544"; then
        version_payloads="$version_payloads $RUN_DIR/version-probe.json.c544"
    fi
    for version_payload in $version_payloads; do
        test -r "$version_payload" || continue
        actual=$(od -An -tx1 -j14 -N12 "$version_payload" | tr -d '[:space:]')
        expected=$(printf '%s%s' "$expected_code" "$expected_wire" | od -An -tx1 | tr -d '[:space:]')
        ssid=$(od -An -tx1 -N2 "$version_payload" | tr -d '[:space:]')
        if test "$ssid" = "$(json_string target_ssid)" && test "$(wc -c < "$version_payload")" -eq 26; then
            test "$version_payload" != "$HOOK_STATUS.lab-c544" || INLINE_VERSION_CURRENT=true
            if test "$actual" = "$expected"; then
                TARGET_VERSION_CONFIRMED=true TARGET_VERSION_SOURCE=C544
            else
                version_conflict=true
            fi
        fi
    done
    # Neither a manual claim nor a second matching observation may conceal
    # a contradictory current C544 from this same update.
    if test "$version_conflict" = true; then
        TARGET_VERSION_CONFIRMED=false TARGET_VERSION_SOURCE=
    fi
}

probe_target_version() {
    completion_recovery_enabled || return 1
    completion_board_ready || return 1
    version_evidence
    test "$INLINE_VERSION_CURRENT" != true || return 0
    boot=$(boot_fingerprint)
    if test "$(cat "$RUN_DIR/version-probe.attempted" 2>/dev/null)" = "$boot"; then
        version_evidence
        return
    fi
    printf '%s\n' "$boot" > "$RUN_DIR/version-probe.attempted"
    "$SHELL_BIN" "$HOOK" version-probe --status "$RUN_DIR/version-probe.json" >> "$LOG" 2>&1
    probe_rc=$?
    if test "$probe_rc" = 0 && test "$(boot_fingerprint)" = "$boot"; then
        od -An -tx1 "$RUN_DIR/version-probe.json.c544" > "$RUN_DIR/version-probe.c544.hex"
        printf '%s\n' "$boot" > "$RUN_DIR/version-probe.boot.tmp"
        mv "$RUN_DIR/version-probe.boot.tmp" "$RUN_DIR/version-probe.boot"
    fi
    version_evidence
}

save_completion_diagnostics() {
    mkdir -p "$RUN_DIR/communication-recovery" || return 1
    cp "$STATUS" "$RUN_DIR/communication-recovery/status.json" || return 1
    for name in runtime.gdb gdb.log gdb-resume.log gdbserver.log; do
        test ! -f "$HOOK_RUNTIME/$name" ||
            tail -c 524288 "$HOOK_RUNTIME/$name" > "$RUN_DIR/communication-recovery/$name" || return 1
    done
    touch "$RUN_DIR/communication-recovery/saved"
}

communication_cleanup_verified() {
    require_mqtt=${1:-true}
    probe_pid=$(cat "$RUN_DIR/version-probe.json.gdb.pid" 2>/dev/null)
    case "$probe_pid" in ''|*[!0-9]*) ;; *) kill -0 "$probe_pid" 2>/dev/null && return 1 ;; esac
    pid=$(single_service_pid) || return 1
    test "$pid" = "$SERVICE_PID" || return 1
    test "$(sha256sum "$SERVICE" | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE_FIXED" || return 1
    state=$(awk '/^State:/ {s=$2} /^TracerPid:/ {t=$2} END {print s,t}' "/proc/$pid/status")
    case "$state" in [RSDI]" 0") ;; *) return 1 ;; esac
    test ! -e "$HOOK_RUNTIME/run.active" || return 1
    mqtt_guard_active && return 1
    watchdogs=$(cat "$HOOK_RUNTIME/watchdogs.pids" 2>/dev/null)
    if test -z "$watchdogs" && { { test -f "$RUN_DIR/reboot-authorized.boot" &&
       test "$(cat "$RUN_DIR/reboot-authorized.boot")" != "$(boot_fingerprint)"; } ||
       { test -n "$BOOT_ID" && test "$BOOT_ID" != "$(boot_fingerprint)"; }; }; then
        watchdogs=$(ps | awk '$4 == "{helloworld}" {print $1}')
        if test ! -f /data/phnixIot4G.tls-lab; then
            set -- $watchdogs
            test "$#" -ge 2 || return 1
        fi
    fi
    test -n "$watchdogs" || { test -f /data/phnixIot4G.tls-lab; } || return 1
    test ! -f /data/phnixIot4G.tls-lab || watchdogs=
    for wd in $watchdogs; do
        wdstate=$(awk '/^State:/ {print $2}' "/proc/$wd/status" 2>/dev/null)
        case "$wdstate" in R|S|D|I) ;; *) return 1 ;; esac
    done
    test "$require_mqtt" = false && return 0
    LC_ALL=C netstat -ntp 2>/dev/null | awk -v owner="$pid/" '($4 ~ /:1883$/ || $5 ~ /:1883$/) && $6=="ESTABLISHED" && index($7,owner)==1 {found=1} END {exit !found}'
}

request_cooperative_detach() {
    completion_board_ready || return 1
    test "$(read_process_u8 "$SERVICE_PID" "$BOARD_OTA_STEP_ADDR")" = 12 || return 1
    debugger=$(cat "$HOOK_RUNTIME/gdb.pid" 2>/dev/null)
    case "$debugger" in ''|*[!0-9]*) return 1 ;; esac
    test "$debugger" -gt 1 || return 1
    cmd=$(tr '\000' ' ' < "/proc/$debugger/cmdline" 2>/dev/null)
    case "$cmd" in *gdb*"-x $HOOK_RUNTIME/runtime.gdb"*) ;; *) return 1 ;; esac
    grep -Fq "$HOOK_STATUS" "$HOOK_RUNTIME/runtime.gdb" || return 1
    test "$(status_string boot_id)" = "$(boot_fingerprint)" || return 1
    test ! -f "$HOOK_RUNTIME/communication-detached" || return 1
    tracer=$(awk '/^TracerPid:/ {print $2}' "/proc/$SERVICE_PID/status")
    owner=$(cat "$HOOK_RUNTIME/gdbserver.pid" 2>/dev/null)
    test "$tracer" = "$owner" || { test -f /data/phnixIot4G.tls-lab && test "$tracer" = 0; } || return 1
    save_completion_diagnostics || return 1
    printf 'set $detach_requested = 1\n' > "$HOOK_RUNTIME/detach-request.gdb.new" || return 1
    mv "$HOOK_RUNTIME/detach-request.gdb.new" "$HOOK_RUNTIME/detach-request.gdb" || return 1
    # At most ONE interrupt per debugger process: while gdbserver does not
    # answer, a second SIGINT makes GDB drop the connection WITHOUT detaching
    # and leaves the service traced by gdbserver (Issue #71 lab finding).
    debugger_identity=$(process_identity "$debugger")
    if test "$(cat "$RUN_DIR/detach-sigint.sent" 2>/dev/null)" = "$debugger_identity"; then
        log_event "cooperative detach: interrupt already sent to debugger $debugger_identity; not repeating"
    else
        printf '%s\n' "$debugger_identity" > "$RUN_DIR/detach-sigint.sent.new" &&
            mv "$RUN_DIR/detach-sigint.sent.new" "$RUN_DIR/detach-sigint.sent" || return 1
        kill -INT "$debugger" || return 1
    fi
    deadline=$(( $(uptime_seconds) + 30 ))
    while test "$(uptime_seconds)" -lt "$deadline"; do
        if test -f "$HOOK_RUNTIME/communication-detached" && communication_cleanup_verified; then
            CLEANUP_CONFIRMED=true RECOVERY=completed DTU_OPERATION_RESTORED=true
            probe_target_version
            communication_cleanup_verified || guarded_result recovery-required recovery-required 110 detach_unconfirmed "Fresh version observation did not leave verified communication. State retained."
            terminal_result recovery-completed completed communication-restored 0 "" "Mainboard success retained; communication restored by verified debugger detach. Check target_version_confirmed separately."

        fi
        sleep 2
    done
    log_event "cooperative detach not verified; preserving service, debugger and OTA state"
    return 1
}

completion_control_identity() {
    test -f "$PACKAGE" && test -f "$PACKAGE_SHA_FILE" || return 1
    test "$(sha256sum "$PACKAGE" | awk '{print toupper($1)}')" = "$(tr -d ' \r\n' < "$PACKAGE_SHA_FILE")" || return 1
    test "$(json_string expected_service_sha256)" = "$EXPECTED_SERVICE_FIXED" || return 1
    test "$(json_string expected_service_build_id)" = "$EXPECTED_BUILD_FIXED" || return 1
    test "$(sha256sum "$HOOK" | awk '{print toupper($1)}')" = "$(json_string hook_sha256)" || return 1
    test "$(sha256sum "$PAYLOAD/dtu_ota_supervisor.sh" | awk '{print toupper($1)}')" = "$(json_string runner_sha256)" || return 1
    test "$(sha256sum "$SERVICE" | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE_FIXED" || return 1
    test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN_ID" || return 1
    test "$(json_string run_id)" = "$RUN_ID" || return 1
    test "$(status_string run_id)" = "$RUN_ID" || return 1
    test "$(wc -l < "$HOOK_STATUS.c36e" | tr -d ' ')" = "$(status_number c36e_event_count)" || return 1
    test "$(tail -n1 "$HOOK_STATUS.c36e" | awk '{print $1}')" = 5 || return 1
    awk '$1==5 {success=1; next} success && $1!=5 {bad=1} END {exit bad}' "$HOOK_STATUS.c36e" || return 1
    SERVICE_PID=$(single_service_pid) || return 1
}

display_confirmation_ready() {
    # This gate records a user's observation only; it never grants detach,
    # reboot, terminal success or cleanup. Keep completion_board_ready strict.
    completion_board_ready && return 0
    test "$BOARD_STEP" = 6 || return 1
    completion_recovery_enabled || return 1
    test "$(status_bool terminal)" = false || return 1
    test "$(status_string phase)" = recovery-required || return 1
    test "$RECOVERY" = required && test "$TRANSFER_STARTED" = true &&
        test "$ORIGINAL_AUTH" = true || return 1
    runner_identity "$(cat "$PID_FILE" 2>/dev/null)" "$RUN_ID" && return 1
    test "$BOARD_SUCCESS_REPORTED" = true &&
        test "$C36E_LAST_STATUS" = 5 && test "$C36E_CONFLICT" = false &&
        test "$C5A8_SENT" = true && test "$OFFSET" -gt 0 &&
        test "$LENGTH" = "$(json_number firmware_size)" &&
        test "$LENGTH" -gt 0 && test "$OFFSET" -lt "$((LENGTH + 168))" &&
        test "$((LENGTH - OFFSET))" -lt 168 || return 1
    test -n "$BOOT_ID" && test "$BOOT_ID" = "$(boot_fingerprint)" || return 1
    test "$(read_process_u8 "$SERVICE_PID" "$BOARD_OTA_STEP_ADDR")" = 6 || return 1
    test -r "$HOOK_STATUS.gdb-events" || return 1
    test "$(wc -l < "$HOOK_STATUS.gdb-events" | tr -d '[:space:]')" = "$GDB_EVENT_COUNT" || return 1
    evidence_now=$(uptime_seconds)
    case "$evidence_now" in ''|*[!0-9]*) return 1 ;; esac
    for observed in "$LAST_TRANSFER_UPTIME" "$LAST_OTA_UPTIME" "$LAST_GDB_UPTIME"; do
        case "$observed" in ''|0|*[!0-9]*) return 1 ;; esac
        test "$((evidence_now - observed))" -ge 60 || return 1
    done
    return 0
}

confirm_display_action() {
    # Display input is the FALLBACK version source (v0.5.5). It records an
    # observation bound to this run; it never grants detach, reboot or cleanup.
    control_lock_or_exit 110
    test "$#" = 3 || exit 110
    wire=$3
    case "$wire" in [0-9][0-9][0-9][0-9]) ;; *) exit 110 ;; esac
    run_binding_identity || exit 110
    load_status_state
    test "$(status_bool terminal)" = false || exit 110
    assess_mainboard_evidence
    case "$MAINBOARD_EVIDENCE" in
        c36e5|c36e5-version) ;;
        *) completion_control_identity && display_confirmation_ready || exit 110 ;;
    esac
    test "$wire" = "$(json_string wire_version)" || exit 110
    printf '%s run:%s\n' "$wire" "$RUN_ID" > "$RUN_DIR/display-version.confirm.tmp.$$" || exit 110
    mv "$RUN_DIR/display-version.confirm.tmp.$$" "$RUN_DIR/display-version.confirm" || exit 110
    if runner_identity "$(cat "$PID_FILE")" "$RUN_ID"; then exit 0; fi
    version_evidence
    SERVICE_PID=$STORED_SERVICE_PID
    if test "$BOARD_STEP" = 6 && test "$MAINBOARD_EVIDENCE" != c36e5; then
        # The existing guard and its reason remain in force. This is evidence,
        # not authorization. Do not drop the OTA lock or alter the service.
        must_write_status running "$(status_string phase)" false "$(status_string reason)" "Display observation recorded; internal board completion and communication recovery remain unconfirmed."
    else
        must_write_status running "$(status_string phase)" false version_confirmed "Running target version confirmed at the display (fallback). DTU operation is reported separately."
    fi
}

recover_communication_action() {
    control_lock_or_exit 110
    completion_control_identity || exit 110
    runner_identity "$(cat "$PID_FILE")" "$RUN_ID" && exit 110
    load_status_state
    completion_board_ready || exit 110
    version_evidence
    request_cooperative_detach || guarded_result recovery-required recovery-required 110 detach_unconfirmed "Cooperative detach could not be verified. No process was forcibly terminated."
}

reboot_check_action() {
    # v0.5.5: a valid, run-bound C36E 5 (or the qualified C544 substitute)
    # allows a DTU restart at once: the new board firmware sent it after its
    # self-check, the promotion runs without the DTU (RE d30daa3/76731be).
    # Without such evidence there is no restart path here at all.
    control_lock_or_exit 110
    run_binding_identity || exit 110
    runner_identity "$(cat "$PID_FILE" 2>/dev/null)" "$RUN_ID" && exit 110
    load_status_state
    test "$(status_bool terminal)" = false || exit 110
    test "$(status_string recovery)" = required || exit 110
    case "$(status_string phase)" in recovery-required|runner-lost) ;; *) exit 110 ;; esac
    test -n "$BOOT_ID" && test "$BOOT_ID" = "$(boot_fingerprint)" || exit 110
    assess_mainboard_evidence
    test "$DTU_RESTART_ALLOWED" = true || exit 110
    now=$(uptime_seconds)
    last=$(status_number last_gdb_uptime)
    case "$now:$last" in *[!0-9:]*|:*|*:) exit 110 ;; esac
    test "$((now - last))" -ge 60 || exit 110
    save_completion_diagnostics || exit 110
    test "$(wc -l < "$HOOK_STATUS.c36e" | tr -d ' ')" = "$(status_number c36e_event_count)" || exit 110
    test "$(wc -l < "$HOOK_STATUS.gdb-events" 2>/dev/null | tr -d ' ')" = "$(status_number gdb_event_count)" || exit 110
    log_event "reboot authorized evidence=$MAINBOARD_EVIDENCE source=${MAINBOARD_VERSION_SOURCE:-none}"
    printf '%s\n' "$(boot_fingerprint)" > "$RUN_DIR/reboot-authorized.boot"
    echo FOXAIR_ACTIVE_REBOOT_ALLOWED
}

reboot_complete_action() {
    # After ANY DTU restart (authorized or not): the original service is a
    # new, untraced process. Mainboard success needs C36E 5 + target version
    # or the C544 substitute; DTU operation is recorded separately and does
    # not hold the mainboard lock (v0.5.5).
    control_lock_or_exit 110
    run_binding_identity || exit 110
    runner_identity "$(cat "$PID_FILE" 2>/dev/null)" "$RUN_ID" && exit 110
    load_status_state
    test "$(status_bool terminal)" = false || exit 110
    test -n "$BOOT_ID" && test "$(boot_fingerprint)" != "$BOOT_ID" || exit 110
    assess_mainboard_evidence
    mainboard_confirmed || guarded_result recovery-required "$(status_string phase)" 110 mainboard_version_pending "DTU restarted; target version not yet readable from the original service (C544 can take about a minute). State retained."
    SERVICE_PID=$(single_service_pid) || SERVICE_PID=0
    if communication_cleanup_verified; then DTU_OPERATION_RESTORED=true CLEANUP_CONFIRMED=true; else DTU_OPERATION_RESTORED=false; fi
    TARGET_VERSION_CONFIRMED=true TARGET_VERSION_SOURCE=$MAINBOARD_VERSION_SOURCE
    BOARD_SUCCESS_CONFIRMED=true RECOVERY=completed PROGRESS=100
    terminal_result mainboard-success completed mainboard-success 0 "" "Mainboard success confirmed ($MAINBOARD_EVIDENCE, version source $MAINBOARD_VERSION_SOURCE). DTU operation restored: $DTU_OPERATION_RESTORED."
}


observe_board_events() {
    if test "$C36E_EVENT_COUNT" -gt 0 && test ! -r "$HOOK_STATUS.c36e"; then
        test "$C36E_CONFLICT" = true || log_event "C36E evidence missing; retaining history and blocking finalization"
        C36E_CONFLICT=true
    fi
    if test -r "$HOOK_STATUS.c36e"; then
        events=$(wc -l < "$HOOK_STATUS.c36e" | tr -d ' ')
        if test "$events" -lt "$C36E_EVENT_COUNT"; then
            test "$C36E_CONFLICT" = true || log_event "C36E evidence truncated; retaining history and blocking finalization"
            C36E_CONFLICT=true
        fi
        if test "$events" -gt "$C36E_EVENT_COUNT"; then
            C36E_INITIAL_STATUS=$(awk 'NR==1 {print $1}' "$HOOK_STATUS.c36e")
            C36E_DUPLICATE_COUNT=$(awk 'NR>1 && $1==p {n++} {p=$1} END {print n+0}' "$HOOK_STATUS.c36e")
            read -r C36E_LAST_STATUS C36E_LAST_BOARD_STEP <<EOF
$(tail -n 1 "$HOOK_STATUS.c36e")
EOF
            awk -v old="$C36E_EVENT_COUNT" -v now="$MONO_NOW" \
                'NR>old {printf "index=%s status=%s board_step=%s observed_uptime=%s\n", NR, $1, $2, now}' \
                "$HOOK_STATUS.c36e" >> "$RUN_DIR/c36e-events.log"
            success_step=$(awk '$1==5 {step=$2; found=1} END {if(found) print step}' "$HOOK_STATUS.c36e")
            conflict=$(awk '$1==5 {success=1; next} success && $1!=5 {bad=1} END {print bad+0}' "$HOOK_STATUS.c36e")
            if test "$conflict" = 1; then
                C36E_CONFLICT=true
                log_event "contradictory C36E after board success; retaining success history and blocking finalization"
            fi
            case "$success_step" in
                ''|*[!0-9]*) ;;
                *) BOARD_SUCCESS_REPORTED=true BOARD_SUCCESS_REPORT_STEP=$success_step ;;
            esac
            C36E_EVENT_COUNT=$events
            LAST_OTA_UPTIME=$MONO_NOW LAST_GDB_UPTIME=$MONO_NOW
            log_event "uptime=$MONO_NOW C36E=$C36E_LAST_STATUS board_step=$C36E_LAST_BOARD_STEP events=$events"
        fi
    fi

    # Event evidence is authoritative on EVERY poll, including polls with no new rows.
    if test "$C36E_EVENT_COUNT" -gt 0; then
        C36E_STATUS=$C36E_LAST_STATUS C36E_SEEN=true
    fi
    if test "${BOARD_SUCCESS_REPORTED:-false}" = true && service_identity_current; then
        current_step=$(read_process_u8 "$SERVICE_PID" "$BOARD_OTA_STEP_ADDR" 2>/dev/null)
        case "$current_step" in ''|*[!0-9]*) ;; *) BOARD_STEP=$current_step ;; esac
    fi
}

capture_debugger_forensics() {
    # Read-only snapshots for Issue #71 watchdog decisions: which side of the
    # GDB <-> gdbserver pair is stuck. Never signals or changes any process.
    # Several snapshots a few seconds apart show whether any thread still
    # moves (wchan/syscall/stat counters) or the whole pair is deadlocked.
    df_round=1
    df_rounds=${FORENSICS_SNAPSHOTS:-3}
    while test "$df_round" -le "$df_rounds"; do
        test "$df_round" = 1 || sleep "${FORENSICS_INTERVAL:-5}"
        capture_debugger_snapshot "$1" "$df_round" "$df_rounds"
        df_round=$((df_round + 1))
    done
}

capture_debugger_snapshot() {
    {
        printf 'uptime=%s reason=%s service_pid=%s snapshot=%s/%s\n' "$(uptime_seconds)" "$1" "$SERVICE_PID" "$2" "$3"
        for df_role in service gdb gdbserver; do
            case "$df_role" in
                service) df_pid=$SERVICE_PID ;;
                *) df_pid=$(cat "$HOOK_RUNTIME/$df_role.pid" 2>/dev/null || true) ;;
            esac
            case "$df_pid" in ''|0|*[!0-9]*) printf '%s pid=unknown\n' "$df_role"; continue ;; esac
            printf '%s pid=%s identity=%s wchan=%s\n' "$df_role" "$df_pid" "$(process_identity "$df_pid")" \
                "$(cat "/proc/$df_pid/wchan" 2>/dev/null || true)"
            awk '/^(State|TracerPid|SigIgn|SigCgt|SigBlk|SigPnd|ShdPnd):/ {printf "  %s %s\n", $1, $2}' "/proc/$df_pid/status" 2>/dev/null || true
            printf '  syscall %s\n' "$(cat "/proc/$df_pid/syscall" 2>/dev/null || true)"
            printf '  children %s\n' "$(cat "/proc/$df_pid/task/$df_pid/children" 2>/dev/null || true)"
            # Every thread: the main thread alone cannot show which LWP the
            # debugger is waiting for (e.g. a breakpoint step-over).
            for df_task in "/proc/$df_pid/task/"*; do
                test -d "$df_task" || continue
                printf '  thread %s tid=%s\n' "$df_role" "${df_task##*/}"
                printf '    wchan %s\n' "$(cat "$df_task/wchan" 2>/dev/null || true)"
                printf '    syscall %s\n' "$(cat "$df_task/syscall" 2>/dev/null || true)"
                printf '    stat %s\n' "$(cat "$df_task/stat" 2>/dev/null || true)"
                sed 's/^/    status /' "$df_task/status" 2>/dev/null || true
                if test -r "$df_task/stack"; then
                    sed 's/^/    stack /' "$df_task/stack" 2>/dev/null || true
                fi
            done
        done
        # gdbserver port 12345 = 0x3039: tx_queue:rx_queue per socket.
        awk 'NR > 1 && ($2 ~ /:3039$/ || $3 ~ /:3039$/) {printf "tcp %s %s st=%s queues=%s\n", $2, $3, $4, $5}' /proc/net/tcp 2>/dev/null || true
        tail -n 5 "$HOOK_RUNTIME/gdb.log" 2>/dev/null | sed 's/^/  gdb.log: /' || true
    } >> "$RUN_DIR/debugger-forensics.txt" 2>/dev/null || true
}

observe_completion() {
    MONO_NOW=$(uptime_seconds)
    case "$MONO_NOW" in ''|*[!0-9]*) return 1 ;; esac
    if test "$OFFSET" -gt "$MONO_LAST_OFFSET"; then
        LAST_TRANSFER_UPTIME=$MONO_NOW
        MONO_LAST_OFFSET=$OFFSET
    fi
    if test -r "$HOOK_STATUS.gdb-events"; then
        n=$(wc -l < "$HOOK_STATUS.gdb-events" | tr -d ' ')
        if test "$n" != "$GDB_EVENT_COUNT"; then
            GDB_EVENT_COUNT=$n
            LAST_GDB_UPTIME=$MONO_NOW
            TRACE_SINCE=0
        fi
    fi
    observe_board_events
    if test "$TRANSFER_STARTED" != true || test "$LENGTH" -le 0 || test "$OFFSET" -lt "$LENGTH"; then
        test "${BOARD_SUCCESS_CONFIRMED:-false}" = true ||
            test "$C36E_LAST_STATUS" = 3 || test "$C36E_LAST_STATUS" = 5 || return 0
    fi
    if test "$FINALIZE_SINCE" = 0; then
        FINALIZE_SINCE=$MONO_NOW
        log_event "uptime=$MONO_NOW monitoring board completion offset=$OFFSET length=$LENGTH"
    fi
    trace=$(awk '/^State:/ {s=$2} /^TracerPid:/ {t=$2} END {print s,t}' "/proc/$SERVICE_PID/status" 2>/dev/null)
    if test "${LAST_TRACE_STATE:-}" != "$SERVICE_PID $trace"; then
        LAST_TRACE_STATE="$SERVICE_PID $trace"
        printf 'uptime=%s service_pid=%s state_tracer=%s gdb_event_count=%s\n' \
            "$MONO_NOW" "$SERVICE_PID" "$trace" "$GDB_EVENT_COUNT" >> "$RUN_DIR/tracer-events.log"
    fi
    tracer_owner=$(cat "$HOOK_RUNTIME/gdbserver.pid" 2>/dev/null || true)
    if test -n "$tracer_owner" && test "$trace" = "t $tracer_owner" &&
       test "$(single_service_pid)" = "$SERVICE_PID"; then
        identity=$(awk '{print $22}' "/proc/$SERVICE_PID/stat" 2>/dev/null):$(awk '{print $22}' "/proc/$tracer_owner/stat" 2>/dev/null)
        case "$identity" in :*|*:) identity= ;; esac
        if test -z "$identity" || test "$TRACE_IDENTITY" != "$SERVICE_PID:$tracer_owner:$identity" || test "$TRACE_SINCE" = 0; then
            TRACE_IDENTITY=$SERVICE_PID:$tracer_owner:$identity
            TRACE_SINCE=$MONO_NOW
        elif test "$((MONO_NOW - TRACE_SINCE))" -ge 60; then
            # Snapshot BEFORE any lab-only detach attempt changes the picture.
            capture_debugger_forensics debugger_tracing_stalled
            version_evidence
            completion_recovery_enabled && request_cooperative_detach || true
            log_event "cooperative detach not verified; preserving the debugger, service and OTA state for diagnostics"
            log_event "uptime=$MONO_NOW tracing stop pid=$SERVICE_PID tracer=$tracer_owner since=$TRACE_SINCE gdb_uptime=$LAST_GDB_UPTIME"
            printf '%s\n' debugger_tracing_stalled > "$RUN_DIR/completion-guard"
            guarded_result recovery-required recovery-required 97 debugger_tracing_stalled "Debugger remained stopped after transfer. Manual recovery required; OTA data and lock retained."
        fi
    else
        TRACE_SINCE=0
    fi
    if test "$((MONO_NOW - FINALIZE_SINCE))" -ge 900; then
        log_event "uptime=$MONO_NOW completion timeout C36E=$C36E_STATUS board_step=$BOARD_STEP trace=$trace"
        capture_debugger_forensics board_completion_timeout
        printf '%s\n' board_completion_timeout > "$RUN_DIR/completion-guard"
        guarded_result recovery-required recovery-required 98 board_completion_timeout "Board completion or debugger cleanup could not be verified within 15 minutes. OTA data and lock retained."
    fi
}

refresh_progress() {
    if test -r /data/phnixIot_device_OTA_INFO && test "$(wc -c < /data/phnixIot_device_OTA_INFO 2>/dev/null)" = 220; then
        next_offset=$(od -An -tu4 -j212 -N4 /data/phnixIot_device_OTA_INFO 2>/dev/null | tr -d ' ')
        next_length=$(od -An -tu4 -j216 -N4 /data/phnixIot_device_OTA_INFO 2>/dev/null | tr -d ' ')
        case "$next_offset" in ''|*[!0-9]*) next_offset=0 ;; esac
        case "$next_length" in ''|*[!0-9]*) next_length=0 ;; esac
        # The original service clears offset/length during terminal cleanup.
        # Preserve the last confirmed transfer counters in the durable result
        # instead of turning a completed N/N transfer back into 0/0.
        if test "$next_length" -gt 0 && { test "$LENGTH" = 0 || test "$next_length" = "$LENGTH"; } && test "$next_offset" -ge "$OFFSET"; then
            OFFSET=$next_offset
            LENGTH=$next_length
            PROGRESS=$((OFFSET * 100 / LENGTH))
            test "$PROGRESS" -le 100 || PROGRESS=100
        fi
    fi
}

run_action() {
    mkdir -p "$RUN_DIR/state" || exit 3
    load_status_state
    test "$(status_string state)" = prepared && test "$(status_bool terminal)" = false || {
        echo "ERROR: run must be prepared and non-terminal before start" >&2
        exit 23
    }
    acquire_lock; lock_rc=$?
    case "$lock_rc" in
        0) ;;
        20) echo "ERROR: another live run owns the active lock" >&2; exit 20 ;;
        21) echo "ERROR: stale or ambiguous active lock; refusing start" >&2; exit 21 ;;
        24) echo "ERROR: DTU reboot reservation blocks start" >&2; exit 24 ;;
        *) echo "ERROR: active lock could not be persisted" >&2; exit 22 ;;
    esac
    load_package; rc=$?
    test "$rc" = 0 || terminal_result failed failed package-preflight "$rc" package_validation_failed "Package changed or became invalid before start (code $rc)."
    printf '%s\n' "$$" > "$PID_FILE"
    printf '%s\n' "$RUN_ID" > "$BASE/last_run_id.tmp.$$" && mv "$BASE/last_run_id.tmp.$$" "$BASE/last_run_id" || persistence_failure
    SERVICE_RESTART_REQUESTED=$RESTART_SERVICE
    MQTT_ISOLATION_REQUESTED=$ISOLATE_MQTT
    BOOT_ID=$(boot_fingerprint)
    STARTED_UPTIME=$(uptime_seconds)
    # Manual recovery (user-requested detach, 45-min LTE restart) is offered on
    # supported hardware; automatic and C544 GDB paths stay QEMU-only.
    COMPLETION_RECOVERY_SCOPE=manual
    completion_recovery_enabled && COMPLETION_RECOVERY_SCOPE=qemu-experimental
    must_write_status running local-preparation false "" "DTU supervisor owns the prepared run."
    cp -p /data/phnixIot_device_OTA_INFO "$RUN_DIR/state/OTA_INFO" || terminal_result failed failed backup 80 backup_failed "Could not persist OTA_INFO backup."
    rm -f "$C36E_EVENTS_FILE"
    sha256sum "$RUN_DIR/state/OTA_INFO" > "$RUN_DIR/state/SHA256SUMS"
    if test "$RESTART_SERVICE" = true; then
        must_write_status running service-restart-wait false "" "Controlled service restart requested; waiting for exactly one new stable, untraced process."
        restart_service; restart_rc=$?
        test "$restart_rc" = 0 || terminal_result failed failed service-restart 81 service_restart_failed "Original service restart was not uniquely stable (code $restart_rc); no OTA action was started."
        load_package; rc=$?
        test "$rc" = 0 || terminal_result failed failed post-restart-preflight "$rc" post_restart_preflight_failed "Prerequisites failed after local service restart (code $rc)."
        SERVICE_RESTART_VERIFIED=true
        must_write_status running service-restart-verified false "" "Exactly one new stable original-service PID was verified after restart."
    fi
    must_write_status running service-ready-wait false "" "Waiting for the local phnixIot4G runtime state to become fully initialized and idle before any runtime hook or OTA action."
    wait_for_service_ready "$SERVICE_READY_TIMEOUT" "$SERVICE_READY_CONFIRM_DELAY"; ready_rc=$?
    case "$ready_rc" in
        0)
            must_write_status running service-ready false "" "Local phnixIot4G state (run step 11, DTU state 4, board step 12 and idle UART send flag) was confirmed twice consecutively before hook start."
            record_board_identity_start "$SERVICE_PID"
            ;;
        2)
            terminal_result failed failed service-ready-wait 83 service_unstable_before_hook "Original service PID changed, became ambiguous or was traced while waiting for local readiness; no hook or OTA action was started."
            ;;
        3)
            terminal_result failed failed service-ready-wait 83 service_state_unreadable_before_hook "The local phnixIot4G runtime state could not be read safely; no hook or OTA action was started."
            ;;
        *)
            terminal_result failed failed service-ready-wait 83 service_not_ready_before_hook "The local phnixIot4G runtime state did not become ready within 120 seconds; no hook or OTA action was started."
            ;;
    esac
    start_http || terminal_result failed failed staging 82 local_http_failed "Local firmware HTTP staging verification failed."
    rm -f "$HOOK_STATUS" "$HOOK_STATUS.c36e" "$HOOK_STATUS.gdb-events" "$HOOK_STATUS.exit" "$ABORT"
    args="run --build-id $EXPECTED_BUILD --command $COMMAND --status $HOOK_STATUS --allow-publish 0023,0053,0083"
    test "$ISOLATE_MQTT" = true && args="$args --isolate-mqtt"
    "$SHELL_BIN" "$HOOK" $args >> "$HOOK_LOG" 2>&1 &
    HOOK_PID=$!
    printf '%s\n' "$HOOK_PID" > "$RUN_DIR/hook.pid"
    must_write_status running hook-started false "" "Runtime hook is a local child of the autonomous DTU supervisor."
    post_abort_logged=0
    FINALIZE_SINCE=0 TRACE_SINCE=0 TRACE_IDENTITY='' GDB_EVENT_COUNT=0
    MONO_NOW=0 MONO_LAST_OFFSET=0 LAST_TRANSFER_UPTIME=0 LAST_OTA_UPTIME=0 LAST_GDB_UPTIME=0
    HOOK_EXIT_RC=''
    while :; do
        refresh_progress
        if mqtt_guard_active; then MQTT_ISOLATED=true; else MQTT_ISOLATED=false; fi
        test -e "$HOOK_RUNTIME/original-service-owns" && ORIGINAL_AUTH=true ABORT_ALLOWED=false
        if test -e "$HOOK_RUNTIME/transfer-started"; then
            TRANSFER_STARTED=true ORIGINAL_AUTH=true ABORT_ALLOWED=false C5A8_SENT=true
        fi
        HOOK_SNAPSHOT=$(cat "$HOOK_STATUS" 2>/dev/null || true)
        phase=$(hook_string phase)
        terminal=$(hook_bool terminal)
        test -n "$phase" || phase=hook-starting
        sticky=$(hook_bool c350_sent); test "$sticky" = true && C350_SENT=true
        sticky=$(hook_bool c357_sent); test "$sticky" = true && C357_SENT=true
        sticky=$(hook_bool c5a8_sent); test "$sticky" = true && C5A8_SENT=true
        seen=$(hook_bool c36e_seen)
        if test "$seen" = true; then
            C36E_SEEN=true
            value=$(hook_number c36e_status); test -n "$value" && C36E_STATUS=$value
        fi
        case "$phase" in
            c350|c350-sent) C350_SENT=true ;;
            same-version|c350-same-version) C350_SENT=true; C36E_SEEN=true; C36E_STATUS=0 ;;
            accepted) C350_SENT=true; C36E_SEEN=true; C36E_STATUS=1; ORIGINAL_AUTH=true; ABORT_ALLOWED=false ;;
            c357) C357_SENT=true ;;
            c5a8) C5A8_SENT=true; TRANSFER_STARTED=true; ORIGINAL_AUTH=true; ABORT_ALLOWED=false ;;
            success-report|failure-report) ORIGINAL_AUTH=true; ABORT_ALLOWED=false ;;
        esac
        step=$(hook_number board_ota_step); test -n "$step" && BOARD_STEP=$step
        observe_completion || guarded_result recovery-required recovery-required 98 uptime_unavailable "Monotonic clock unavailable; OTA data and lock retained."
        restored=$(hook_bool state_restored); test -n "$restored" && STATE_RESTORED=$restored
        if test -f "$ABORT"; then
            if test "$ABORT_ALLOWED" = true; then
                log_event "abort request accepted before point-of-no-return"
                if kill -0 "$HOOK_PID" 2>/dev/null && restore_original_confirmed "$RUN_DIR/abort-status.json"; then
                    RECOVERY=completed STATE_RESTORED=true
                    terminal_result aborted-before-transfer aborted aborted-before-transfer 130 abort_requested "Abort request completed using the validated pre-transfer recovery path."
                fi
                STATE_RESTORED=false
                guarded_result recovery-required recovery-required 131 restore_unconfirmed "Abort restore was not unambiguously confirmed; lock and diagnostics retained."
            elif test "$post_abort_logged" = 0; then
                post_abort_logged=1
                log_event "abort request refused after point-of-no-return; observation continues"
            fi
        fi
        if test "$terminal" = true; then
            case "$phase" in
                same-version|c350-same-version)
                    restore_original_confirmed "$RUN_DIR/recovery-status.json" || guarded_result recovery-required same-version-restore 94 restore_unconfirmed "Same-version ended but original-restored could not be reconfirmed."
                    C350_SENT=true C36E_SEEN=true C36E_STATUS=0 STATE_RESTORED=true RECOVERY=completed PROGRESS=0
                    terminal_result same-version completed same-version 0 "" "Mainboard rejected the equal version safely; no firmware blocks were transferred."
                    ;;
                success)
                    test "$C36E_CONFLICT" = false ||
                        guarded_result recovery-required recovery-required 99 c36e_conflict "Contradictory board status after success report. Evidence and lock retained."
                    test "$BOARD_STEP" = 12 || guarded_result recovery-required recovery-required 90 missing_step12 "Hook claimed success without board OTA step 12."
                    BOARD_SUCCESS_CONFIRMED=true
                    if kill -0 "$HOOK_PID" 2>/dev/null; then
                        must_write_status running board-confirmed-cleanup false "" "Board success confirmed; waiting for debugger detach and cleanup."
                        sleep 2
                        continue
                    fi
                    if test -z "$HOOK_EXIT_RC"; then
                        wait "$HOOK_PID" 2>/dev/null; HOOK_EXIT_RC=$?
                    fi
                    finished_pid=$(single_service_pid) || finished_pid=0
                    test "$finished_pid" = "$SERVICE_PID" ||
                        guarded_result recovery-required recovery-required 99 service_identity_changed "Board success confirmed; original service identity changed before cleanup confirmation."
                    test "$(sha256sum "$SERVICE" | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE" ||
                        guarded_result recovery-required recovery-required 99 service_identity_changed "Board success confirmed; original service hash changed."
                    service_state=$(awk '/^State:/ {s=$2} /^TracerPid:/ {t=$2} END {print s,t}' "/proc/$SERVICE_PID/status" 2>/dev/null)
                    case "$service_state" in [RSDI]" 0") detached=true ;; *) detached=false ;; esac
                    log_completion_checks
                    if test "$HOOK_EXIT_RC" != 0 || test "$detached" != true ||
                       test -e "$HOOK_RUNTIME/run.active" || test -e "$HOOK_RUNTIME/gdb.pid" ||
                       test -e "$HOOK_RUNTIME/gdbserver.pid" || mqtt_guard_active; then
                        guarded_result recovery-required recovery-required 99 detach_unconfirmed "Board success confirmed; debugger detach or cleanup could not be verified."
                    fi
                    if ! test -f /data/phnixIot4G.tls-lab; then
                        watchdogs=$(cat "$HOOK_RUNTIME/watchdogs.pids" 2>/dev/null || true)
                        test -n "$watchdogs" || guarded_result recovery-required recovery-required 99 watchdogs_unconfirmed "Board success confirmed; watchdog identities are unavailable."
                        for wd in $watchdogs; do
                            wd_state=$(awk '/^State:/ {print $2}' "/proc/$wd/status" 2>/dev/null)
                            case "$wd_state" in
                                R|S|D|I) ;;
                                *) guarded_result recovery-required recovery-required 99 watchdogs_unconfirmed "Board success confirmed; watchdog resume could not be verified." ;;
                            esac
                        done
                    fi
                    probe_target_version
                    communication_cleanup_verified false || guarded_result recovery-required recovery-required 99 communication_unconfirmed "Board success confirmed; communication after version observation could not be verified."
                    CLEANUP_CONFIRMED=true DTU_OPERATION_RESTORED=true
                    stop_http
                    PROGRESS=100
                    terminal_result success completed success 0 "" "Mainboard success, final step 12 and debugger detach were confirmed."
                    ;;
                failed)
                    RECOVERY=required
                    terminal_result failed failed failed 91 board_update_failed "Mainboard failure report reached the validated terminal boundary."
                    ;;
                precondition-rejected|parser-rejected)
                    restore_original_confirmed "$RUN_DIR/recovery-status.json" || guarded_result recovery-required "$phase" 94 restore_unconfirmed "Pre-authority rejection restore was not unambiguously confirmed."
                    RECOVERY=completed STATE_RESTORED=true
                    terminal_result recovery-completed failed "$phase" 92 "$phase" "OTA was rejected before authority handoff and persistent state was restored."
                    ;;
                *)
                    RECOVERY=required
                    terminal_result recovery-required failed "$phase" 93 unexpected_terminal_hook_state "Unexpected terminal hook phase."
                    ;;
            esac
        fi
        if ! kill -0 "$HOOK_PID" 2>/dev/null; then
            wait "$HOOK_PID" 2>/dev/null; hook_rc=$?
            if test "$ORIGINAL_AUTH" = true; then
                if recover_after_hook_loss; then
                    C5A8_STALL_LAST_OFFSET=$OFFSET
                    C5A8_STALL_ELAPSED=0
                    continue
                fi
                RECOVERY=required
                log_event "automatic resume failed: $RECOVERY_ERROR"
                guarded_result recovery-required recovery-required 95 hook_monitor_lost "$RECOVERY_ERROR Original service state, HTTP and lock remain untouched."
            fi
            if restore_original_confirmed "$RUN_DIR/recovery-status.json"; then
                RECOVERY=completed STATE_RESTORED=true
                terminal_result recovery-completed failed hook-ended-before-authority "$hook_rc" hook_ended "Hook ended before authority handoff and original-restored was confirmed."
            fi
            STATE_RESTORED=false
            guarded_result recovery-required hook-ended-before-authority "$hook_rc" restore_unconfirmed "Hook ended before authority and restore was not unambiguously confirmed."
        fi

        # No extra modem polling: the persisted PHNIX offset was already
        # refreshed at the top of this existing monitor iteration. Count only
        # only while a partial C5A8 transfer is authoritative.
        if test "$TRANSFER_STARTED" = true && test "$LENGTH" -gt 0 && test "$OFFSET" -lt "$LENGTH"; then
            if test "$OFFSET" -gt "$C5A8_STALL_LAST_OFFSET"; then
                C5A8_STALL_LAST_OFFSET=$OFFSET
                C5A8_STALL_ELAPSED=0
            else
                C5A8_STALL_ELAPSED=$((C5A8_STALL_ELAPSED + 2))
            fi
            if test "$C5A8_STALL_ELAPSED" -ge "$C5A8_STALL_TIMEOUT"; then
                if recover_after_transfer_stall; then
                    C5A8_STALL_LAST_OFFSET=$OFFSET
                    C5A8_STALL_ELAPSED=0
                    continue
                fi
                RECOVERY=required
                log_event "automatic stalled-transfer recovery failed: $RECOVERY_ERROR"
                guarded_result recovery-required recovery-required 96 transfer_stalled "$RECOVERY_ERROR Persistent OTA state, HTTP staging and lock remain retained for diagnostics."
            fi
        else
            C5A8_STALL_LAST_OFFSET=$OFFSET
            C5A8_STALL_ELAPSED=0
        fi

        detail="Autonomous DTU OTA is running."
        test -f "$ABORT" && test "$ABORT_ALLOWED" = false && detail="Abort request recorded but refused after point-of-no-return; original service continues."
        must_write_status running "$phase" false "" "$detail"
        sleep 2
    done
}

process_identity() {
    # "pid:start-ticks" from /proc/PID/stat; empty ticks for a vanished PID.
    # Distinguishes a reused PID from the process originally observed.
    pi_ticks=$(awk '{print $22}' "/proc/$1/stat" 2>/dev/null || true)
    case "$pi_ticks" in ''|*[!0-9]*) pi_ticks= ;; esac
    printf '%s:%s\n' "$1" "$pi_ticks"
}

service_identity_current() {
    # Unknown or not-yet-refreshed identity keeps the previous behaviour; a
    # recorded identity for THIS pid must still match (no PID reuse).
    case "$SERVICE_IDENTITY" in
        "$SERVICE_PID":?*) test "$(process_identity "$SERVICE_PID")" = "$SERVICE_IDENTITY" ;;
        *) return 0 ;;
    esac
}

CONTROL_LOCK=$RUN_DIR/control.lock
CONTROL_LOCK_HELD=false

control_lock_owner() {
    printf '%s %s\n' "$(process_identity "$$")" "$(boot_fingerprint)"
}

control_lock_acquire() {
    # Serializes classify finalization and every completion/recovery action
    # of this run. mkdir is atomic; a lock is reaped only when its recorded
    # owner is provably gone (other boot or other process identity), and only
    # while holding a second lock that is itself never reaped automatically.
    if ! mkdir "$CONTROL_LOCK" 2>/dev/null; then
        mkdir "$CONTROL_LOCK.reap" 2>/dev/null || return 1
        read -r cl_identity cl_boot cl_extra 2>/dev/null < "$CONTROL_LOCK/owner" || cl_identity=
        if test -n "$cl_identity" && test -n "${cl_boot:-}" && test -z "${cl_extra:-}"; then
            cl_pid=${cl_identity%%:*}
            case "$cl_pid" in
                ''|*[!0-9]*) ;;
                *)
                    if test "$cl_boot" != "$(boot_fingerprint)" ||
                       test "$(process_identity "$cl_pid")" != "$cl_identity"; then
                        rm -f "$CONTROL_LOCK/owner"
                        rmdir "$CONTROL_LOCK" 2>/dev/null || true
                    fi
                    ;;
            esac
        fi
        rmdir "$CONTROL_LOCK.reap" 2>/dev/null || true
        mkdir "$CONTROL_LOCK" 2>/dev/null || return 1
    fi
    if ! control_lock_owner > "$CONTROL_LOCK/owner"; then
        rmdir "$CONTROL_LOCK" 2>/dev/null || true
        return 1
    fi
    CONTROL_LOCK_HELD=true
}

control_lock_release() {
    test "$CONTROL_LOCK_HELD" = true || return 0
    CONTROL_LOCK_HELD=false
    test "$(cat "$CONTROL_LOCK/owner" 2>/dev/null)" = "$(control_lock_owner)" || return 0
    rm -f "$CONTROL_LOCK/owner"
    rmdir "$CONTROL_LOCK" 2>/dev/null || true
}

control_lock_or_exit() {
    control_lock_acquire || { echo "ERROR: another completion or recovery action is active for this run" >&2; exit "$1"; }
    trap control_lock_release EXIT
}

late_hook_completion_verified() {
    # Issue #71: the completion watchdogs stop the supervisor while its hook
    # may still be alive, e.g. after a transient debugger stall. If that hook
    # later finishes on its own, re-apply the UNCHANGED strict success
    # boundary of run_action. Caller holds the control lock. This never
    # signals, detaches, restarts or reflashes anything.
    case "$(cat "$RUN_DIR/completion-guard" 2>/dev/null)" in
        debugger_tracing_stalled|board_completion_timeout) ;;
        *) return 1 ;;
    esac
    late_boot=$(boot_fingerprint)
    test -n "$BOOT_ID" && test -n "$late_boot" && test "$BOOT_ID" = "$late_boot" || return 1
    test "$TRANSFER_STARTED" = true || return 1
    # Exit proof: written by the hook's EXIT trap only after its cleanup
    # returned; it carries the same status wait() reports in run_action.
    case "$STORED_HOOK_PID" in ''|0|*[!0-9]*) return 1 ;; esac
    test -r "$HOOK_STATUS.exit" || return 1
    late_rc= late_pid= late_extra=
    read -r late_rc late_pid late_extra < "$HOOK_STATUS.exit" || return 1
    test -z "$late_extra" && test "$late_pid" = "$STORED_HOOK_PID" && test "$late_rc" = 0 || return 1
    late_hook_cmd=$(tr '\000' ' ' < "/proc/$STORED_HOOK_PID/cmdline" 2>/dev/null || true)
    case "$late_hook_cmd" in *"$HOOK"*) return 1 ;; esac
    HOOK_SNAPSHOT=$(cat "$HOOK_STATUS" 2>/dev/null || true)
    test "$(hook_string phase)" = success || return 1
    test "$(hook_bool terminal)" = true || return 1
    test "$(hook_number board_ota_step)" = 12 || return 1
    # The run's service identity, never the currently running process.
    case "$STORED_SERVICE_PID" in ''|0|*[!0-9]*) return 1 ;; esac
    case "$SERVICE_IDENTITY" in "$STORED_SERVICE_PID":?*) ;; *) return 1 ;; esac
    completion_control_identity || return 1
    test "$SERVICE_PID" = "$STORED_SERVICE_PID" || return 1
    test "$(process_identity "$SERVICE_PID")" = "$SERVICE_IDENTITY" || return 1
    test "$BOARD_SUCCESS_REPORTED" = true || return 1
    test "$C36E_CONFLICT" = false || return 1
    test "$C36E_LAST_STATUS" = 5 || return 1
    test "$(read_process_u8 "$SERVICE_PID" "$BOARD_OTA_STEP_ADDR")" = 12 || return 1
    BOARD_STEP=12
    test ! -e "$HOOK_RUNTIME/run.active" || return 1
    test ! -e "$HOOK_RUNTIME/gdb.pid" || return 1
    test ! -e "$HOOK_RUNTIME/gdbserver.pid" || return 1
    if ! test -f /data/phnixIot4G.tls-lab; then
        late_watchdogs=$(cat "$HOOK_RUNTIME/watchdogs.pids" 2>/dev/null || true)
        test -n "$late_watchdogs" || return 1
        for late_wd in $late_watchdogs; do
            late_wd_state=$(awk '/^State:/ {print $2}' "/proc/$late_wd/status" 2>/dev/null)
            case "$late_wd_state" in R|S|D|I) ;; *) return 1 ;; esac
        done
    fi
    communication_cleanup_verified false
}

finalize_late_hook_success() {
    # Caller holds the control lock. Status first: if persisting fails,
    # persistence_failure keeps the OTA lock and HTTP staging for diagnosis.
    BOARD_SUCCESS_CONFIRMED=true CLEANUP_CONFIRMED=true ABORT_ALLOWED=false
    RESULT_TYPE=success PROGRESS=100 HOOK_PID=$STORED_HOOK_PID MQTT_ISOLATED=false
    if test "${RECOVERY_ATTEMPTS:-0}" -gt 0; then RECOVERY=completed; else RECOVERY=not-required; fi
    version_evidence || true
    must_write_status completed success true "" "Hook finished after the completion guard; mainboard success, final step 12, hook exit 0 and debugger detach were verified afterwards."
    cp "$STATUS" "$RESULT.tmp.$$" 2>/dev/null && mv "$RESULT.tmp.$$" "$RESULT" 2>/dev/null || persistence_failure
    log_event "late terminal result=success after completion guard $(cat "$RUN_DIR/completion-guard" 2>/dev/null)"
    stop_http
    # The guarded runner is gone; clear only this run's lock with a dead owner.
    if test -d "$LOCK" && test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN_ID"; then
        lock_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
        if ! runner_identity "$lock_pid" "$RUN_ID"; then
            rm -f "$LOCK/run_id" "$LOCK/pid" "$LOCK/started_at"
            rmdir "$LOCK" 2>/dev/null || true
        fi
    fi
    exit 0
}

classify_action() {
    test -r "$STATUS" || exit 0
    test "$(status_bool terminal)" = true && exit 0
    test -f "$RUN_DIR/status-persistence-failed" && exit 0
    # A completed preflight is intentionally non-terminal because start may
    # follow later.  The short-lived preflight PID is not an orphaned OTA.
    test "$(status_string state)" = prepared && exit 0
    pid=$(sed -n 's/.*"runner_pid":\([0-9][0-9]*\).*/\1/p' "$STATUS" | head -n 1)
    runner_identity "$pid" "$RUN_ID" && exit 0
    load_status_state
    saved_boot=$BOOT_ID
    current_boot=$(boot_fingerprint)
    if test -n "$saved_boot" && test "$saved_boot" != "$current_boot"; then
        loss_phase=reboot-detected
        loss_reason=reboot_detected
        loss_detail="DTU boot fingerprint changed while the runner was active."
    else
        # A controlled guard already recorded the failure in this boot.
        if test "$(status_string phase)" = recovery-required; then
            # A guarded runner can exit before a delayed board message arrives.
            # Refresh evidence only; never signal, restart, resume or drop lock.
            # A parallel status read or recovery action owns the run: skip.
            control_lock_acquire || exit 0
            trap control_lock_release EXIT
            test "$(status_bool terminal)" = true && exit 0
            test "$(status_string phase)" = recovery-required || exit 0
            load_status_state
            previous_count=$C36E_EVENT_COUNT previous_conflict=$C36E_CONFLICT
            MONO_NOW=$(uptime_seconds)
            # Keep the run's own service PID/identity; a restarted service must
            # stay detectable and must never be read as the original process.
            SERVICE_PID=$STORED_SERVICE_PID IDENTITY_FROZEN=true
            observe_board_events
            previous_evidence=$MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE
            assess_mainboard_evidence
            if test "$C36E_EVENT_COUNT" != "$previous_count" || test "$C36E_CONFLICT" != "$previous_conflict" ||
               test "$MAINBOARD_EVIDENCE:$MAINBOARD_VERSION_SOURCE" != "$previous_evidence"; then
                must_write_status running recovery-required false completion_evidence_updated "Late board evidence recorded; LTE cleanup remains unconfirmed and the lock is retained."
            fi
            if test -f "$RUN_DIR/completion-guard" && late_hook_completion_verified; then
                finalize_late_hook_success
            fi
            exit 0
        fi
        loss_phase=runner-lost
        loss_reason=runner_lost
        loss_detail="Runner process disappeared during the same DTU boot."
    fi
    RECOVERY=required ABORT_ALLOWED=false RESULT_TYPE=$loss_phase
    assess_mainboard_evidence
    if test "$TRANSFER_STARTED" = true || test "$ORIGINAL_AUTH" = true; then
        must_write_status running "$loss_phase" false "$loss_reason" "$loss_detail After authority handoff lock and HTTP remain retained; no automatic restore is attempted."
        exit 0
    else
        RESULT_TYPE=orphaned ABORT_ALLOWED=true
        must_write_status failed orphaned-run true orphaned_run "$loss_detail It occurred before authority handoff and is not automatically resumed."
    fi
    cp "$STATUS" "$RESULT.tmp.$$" 2>/dev/null && mv "$RESULT.tmp.$$" "$RESULT" 2>/dev/null || persistence_failure
    # A dead owner must not block every future run.  Retain the complete run
    # directory/result for diagnosis, but clear only the exactly matched,
    # proven-dead lock.  No OTA state is restored and no run is resumed.
    if test -d "$LOCK" && test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN_ID"; then
        lock_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
        if ! runner_identity "$lock_pid" "$RUN_ID"; then
            rm -f "$LOCK/run_id" "$LOCK/pid" "$LOCK/started_at"
            rmdir "$LOCK" 2>/dev/null || true
        fi
    fi
}

ack_action() {
    test "$(status_bool terminal)" = true || { echo "ERROR: run is not terminal" >&2; exit 100; }
    touch "$RUN_DIR/acknowledged"
}

cleanup_action() {
    test "$(status_bool terminal)" = true || { echo "ERROR: run is not terminal" >&2; exit 100; }
    test -f "$RUN_DIR/acknowledged" || { echo "ERROR: run is not acknowledged" >&2; exit 101; }
    type=$(status_string result_type)
    case "$type" in success|mainboard-success|same-version|recovery-completed|aborted-before-transfer|discarded) ;; *) echo "ERROR: diagnostics retained for result $type" >&2; exit 102 ;; esac
    pid=$(cat "$PID_FILE" 2>/dev/null || true)
    runner_identity "$pid" "$RUN_ID" && { echo "ERROR: runner still active" >&2; exit 103; }
    if test -d "$LOCK" && test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN_ID"; then
        lock_pid=$(cat "$LOCK/pid" 2>/dev/null || true)
        runner_identity "$lock_pid" "$RUN_ID" && { echo "ERROR: live lock owner" >&2; exit 104; }
        rm -f "$LOCK/run_id" "$LOCK/pid" "$LOCK/started_at"; rmdir "$LOCK" 2>/dev/null || true
    fi
    if test "$(cat "$BASE/last_run_id" 2>/dev/null || true)" = "$RUN_ID"; then
        rm -f "$BASE/last_run_id"
    fi
    rm -rf "$RUN_DIR"
}

# ---- v0.5.5: graded mainboard evidence, passive C544 identity, readiness ----
# Mainboard success, DTU operation and readiness for the next update are
# separate states (RE FoxAir_private 76731be section 14). Everything here is
# read-only: process memory is only read, OTA_INFO is never written.

hex_of() { printf '%s' "$1" | od -An -v -tx1 | tr -d ' \r\n'; }

board_identity_hex() {
    # Fields written only by board_softcode_ver_handle (C544); .bss, zero at
    # process start. Prints "<code-hex>:<version-hex>" for "NNNNNNNN\0" and
    # "Vx.y\0", fails for empty or unreadable values.
    bi_pid=$1
    case "$bi_pid" in ''|0|*[!0-9]*) return 1 ;; esac
    bi_code=$(dd if="/proc/$bi_pid/mem" bs=1 skip="$BOARD_SW_CODE_ADDR" count=9 2>/dev/null | od -An -v -tx1 2>/dev/null | tr -d ' \r\n')
    bi_ver=$(dd if="/proc/$bi_pid/mem" bs=1 skip="$BOARD_SW_VERSION_ADDR" count=5 2>/dev/null | od -An -v -tx1 2>/dev/null | tr -d ' \r\n')
    printf '%s\n' "$bi_code" | grep -Eq '^(3[0-9]|4[1-9a-f]|5[0-9a]){8}00$' || return 1
    printf '%s\n' "$bi_ver" | grep -Eq '^563[0-9]2e3[0-9]00$' || return 1
    printf '%s:%s\n' "$bi_code" "$bi_ver"
}

wire_to_display_hex() {
    case "$1" in 00[0-9][0-9]) ;; *) return 1 ;; esac
    printf '%s00\n' "$(hex_of "V$(printf '%s' "$1" | cut -c3).$(printf '%s' "$1" | cut -c4)")"
}

expected_identity_hex() {
    ei_code=$(json_string software_code)
    case "$ei_code" in ????????) ;; *) return 1 ;; esac
    ei_ver=$(wire_to_display_hex "$(json_string wire_version)") || return 1
    printf '%s00:%s\n' "$(hex_of "$ei_code")" "$ei_ver"
}

process_start_uptime() {
    # /proc/PID/stat field 22 is in USER_HZ (100 on ARM Linux).
    ps_ticks=$(awk '{print $22}' "/proc/$1/stat" 2>/dev/null)
    case "$ps_ticks" in ''|*[!0-9]*) return 1 ;; esac
    echo $((ps_ticks / 100))
}

record_board_identity_start() {
    rb_hex=$(board_identity_hex "$1") || rb_hex=
    printf '%s %s\n' "$(process_identity "$1")" "$rb_hex" > "$RUN_DIR/board-identity.start" 2>/dev/null || true
    log_event "board identity at start pid=$1 ram=${rb_hex:-unknown}"
}

ram_target_identity() {
    # Prints the freshness source when the CURRENT original process holds
    # the target identity and that value must postdate the transfer end:
    # a process started after the transfer end (new boot or later start)
    # can only hold a value from a C544 it processed itself (RE 13.2/13.3).
    rt_expected=$(expected_identity_hex) || return 1
    rt_pid=$(single_service_pid) || return 1
    test "$(sha256sum "$SERVICE" 2>/dev/null | awk '{print toupper($1)}')" = "$EXPECTED_SERVICE_FIXED" || return 1
    rt_actual=$(board_identity_hex "$rt_pid") || return 1
    test "$rt_actual" = "$rt_expected" || return 1
    if test -n "$BOOT_ID" && test "$(boot_fingerprint)" != "$BOOT_ID"; then
        echo ram-new-boot
        return 0
    fi
    rt_started=$(process_start_uptime "$rt_pid") || return 1
    rt_end=${LAST_TRANSFER_UPTIME:-0}
    case "$rt_end" in ''|*[!0-9]*) rt_end=0 ;; esac
    if test "$rt_end" -gt 0 && test "$rt_started" -gt "$rt_end"; then
        echo ram-new-process
        return 0
    fi
    # The run's own process: only a proven change from the recorded start
    # identity of exactly this process counts.
    rt_base_identity= rt_base_hex=
    read -r rt_base_identity rt_base_hex < "$RUN_DIR/board-identity.start" 2>/dev/null || return 1
    test "$rt_base_identity" = "$(process_identity "$rt_pid")" || return 1
    test -n "$rt_base_hex" && test "$rt_base_hex" != "$rt_expected" || return 1
    echo ram-changed
}

display_target_confirmed() {
    # Fallback only. Bound to this run (v0.5.5) or, legacy, to the boot.
    test -r "$RUN_DIR/display-version.confirm" || return 1
    dc_wire= dc_bind= dc_extra=
    read -r dc_wire dc_bind dc_extra < "$RUN_DIR/display-version.confirm" || return 1
    test -z "$dc_extra" && test "$dc_wire" = "$(json_string wire_version)" || return 1
    test "$dc_bind" = "run:$RUN_ID" || test "$dc_bind" = "$(boot_fingerprint)"
}

transfer_complete_ok() {
    tc_size=$(json_number firmware_size)
    case "$tc_size:$OFFSET:$LENGTH" in *[!0-9:]*|:*|*::*|*:) return 1 ;; esac
    test "$C5A8_SENT" = true && test "$LENGTH" = "$tc_size" && test "$LENGTH" -gt 0 &&
        test "$OFFSET" -gt 0 && test "$OFFSET" -lt "$((LENGTH + 168))" &&
        test "$((LENGTH - OFFSET))" -lt 168
}

c36e_has() { awk -v s="$1" '$1==s {f=1} END {exit !f}' "$HOOK_STATUS.c36e" 2>/dev/null; }

c36e_history_ok() {
    # Run-bound history: C350 accepted (C36E 1), no 4/6 after 3, nothing but
    # identical repeats after 5, and no truncation.
    test -r "$HOOK_STATUS.c36e" || return 1
    test "$(wc -l < "$HOOK_STATUS.c36e" | tr -d ' ')" = "$C36E_EVENT_COUNT" || return 1
    awk '$1==1 {acc=1} $1==3 {staged=1} staged && ($1==4 || $1==6) {bad=1} ok5 && $1!=5 {bad=1} $1==5 {ok5=1} END {exit !(acc && !bad)}' "$HOOK_STATUS.c36e"
}

assess_mainboard_evidence() {
    # Graded evidence (Dominik, 12.12.2026):
    #   transfer-complete  100 %: no success, restart stays locked
    #   c36e3              board is processing the image
    #   c36e5              board reports success: DTU restart allowed
    #   c36e5-version      C36E 5 + target version (RAM, display fallback)
    #   c544               no C36E 5, but qualified C544 substitute
    MAINBOARD_EVIDENCE=none MAINBOARD_VERSION_SOURCE= DTU_RESTART_ALLOWED=false
    transfer_complete_ok || return 0
    MAINBOARD_EVIDENCE=transfer-complete
    test "$C36E_CONFLICT" = false || return 0
    c36e_history_ok || return 0
    c36e_has 3 && MAINBOARD_EVIDENCE=c36e3
    if c36e_has 5; then
        MAINBOARD_EVIDENCE=c36e5 DTU_RESTART_ALLOWED=true
        if am_src=$(ram_target_identity); then
            MAINBOARD_EVIDENCE=c36e5-version MAINBOARD_VERSION_SOURCE=$am_src
        elif display_target_confirmed; then
            MAINBOARD_EVIDENCE=c36e5-version MAINBOARD_VERSION_SOURCE=display
        fi
        return 0
    fi
    if am_src=$(ram_target_identity); then
        MAINBOARD_EVIDENCE=c544 MAINBOARD_VERSION_SOURCE=$am_src DTU_RESTART_ALLOWED=true
    fi
    return 0
}

mainboard_confirmed() {
    case "$MAINBOARD_EVIDENCE" in c36e5-version|c544) return 0 ;; *) return 1 ;; esac
}

run_binding_identity() {
    # Package, hook, runner and service hashes plus lock and run identity.
    # Unlike completion_control_identity it does not require C36E 5, so the
    # C544 substitute can use it. Never compares live service PIDs.
    test -f "$PACKAGE" && test -f "$PACKAGE_SHA_FILE" || return 1
    test "$(sha256sum "$PACKAGE" | awk '{print toupper($1)}')" = "$(tr -d ' \r\n' < "$PACKAGE_SHA_FILE")" || return 1
    test "$(json_string expected_service_sha256)" = "$EXPECTED_SERVICE_FIXED" || return 1
    test "$(json_string expected_service_build_id)" = "$EXPECTED_BUILD_FIXED" || return 1
    test "$(sha256sum "$HOOK" | awk '{print toupper($1)}')" = "$(json_string hook_sha256)" || return 1
    test "$(sha256sum "$PAYLOAD/dtu_ota_supervisor.sh" | awk '{print toupper($1)}')" = "$(json_string runner_sha256)" || return 1
    test "$(cat "$LOCK/run_id" 2>/dev/null)" = "$RUN_ID" || return 1
    test "$(json_string run_id)" = "$RUN_ID" || return 1
    test "$(status_string run_id)" = "$RUN_ID" || return 1
    test "$(wc -l < "$HOOK_STATUS.c36e" | tr -d ' ')" = "$(status_number c36e_event_count)" || return 1
}

ota_info_crc_ok() {
    # CRC-16/X-25 over bytes 4..219, stored as little-endian uint32 at 0..3.
    oc_stored=$(od -An -tu4 -N4 "$1" 2>/dev/null | tr -d ' \r\n')
    case "$oc_stored" in ''|*[!0-9]*) return 1 ;; esac
    # Plain arithmetic: BusyBox and mawk differ in bitwise helpers.
    oc_calc=$(od -An -v -tu1 -j4 -N216 "$1" 2>/dev/null | awk '
        function bx(a, b,   r, p) {
            r = 0; p = 1
            while (a > 0 || b > 0) { if ((a % 2) != (b % 2)) r += p; a = int(a / 2); b = int(b / 2); p *= 2 }
            return r
        }
        BEGIN {c = 65535; n = 0}
        {for (i = 1; i <= NF; i++) {
            n++
            c = bx(c, $i)
            for (k = 0; k < 8; k++) { if (c % 2) c = bx(int(c / 2), 33800); else c = int(c / 2) }
        }}
        END {if (n == 216) print bx(c, 65535)}')
    test -n "$oc_calc" && test "$oc_calc" = "$oc_stored"
}

ota_info_readiness() {
    # Read-only. 0 = ready, 1 = warn (historic offset == length), 145 =
    # invalid file, 146 = resumable state with differing or unknown board.
    oi=${OTA_INFO_FILE:-/data/phnixIot_device_OTA_INFO}
    test -r "$oi" && test "$(wc -c < "$oi" 2>/dev/null | tr -d ' ')" = 220 || return 145
    ota_info_crc_ok "$oi" || return 145
    oi_offset=$(od -An -tu4 -j212 -N4 "$oi" 2>/dev/null | tr -d ' \r\n')
    oi_length=$(od -An -tu4 -j216 -N4 "$oi" 2>/dev/null | tr -d ' \r\n')
    case "$oi_offset:$oi_length" in *[!0-9:]*|:*|*:) return 145 ;; esac
    test "$oi_offset" = 0 && return 0
    test "$oi_length" -gt 0 && test "$oi_offset" = "$oi_length" && return 1
    test "$oi_length" -gt 0 && test "$oi_offset" -lt "$oi_length" || {
        # offset > length or length 0 with offset: no resume path (RE 13.3).
        return 1
    }
    # 0 < offset < length: the next C544 auto-resumes the old order when the
    # board reports the same code but another version (RE 13.3).
    oi_board=$(board_identity_hex "$SERVICE_PID") || return 146
    oi_code=$(od -An -v -tx1 -j198 -N9 "$oi" 2>/dev/null | tr -d ' \r\n')
    oi_wire=$(dd if="$oi" bs=1 skip=207 count=4 2>/dev/null)
    test "${oi_board%%:*}" = "$oi_code" || return 0
    oi_target=$(wire_to_display_hex "$oi_wire") || return 146
    test "${oi_board#*:}" = "$oi_target" && return 0
    return 146
}

service_idle_flags_ok() {
    # Step 12, run step 11 and, where the RE has the addresses, the OTA idle
    # flags ota_info[0]/[0x0A]/[0x16] and app[1] = 0 (RE 76731be 14.2 C).
    si_pid=$1
    test "$(read_process_u8 "$si_pid" "$BOARD_OTA_STEP_ADDR")" = 12 || return 1
    test "$(read_process_u8 "$si_pid" "$DTU_RUN_STEP_ADDR")" = 11 || return 1
    for si_addr in $OTA_IDLE_FLAG_ADDRS; do
        test "$(read_process_u8 "$si_pid" "$si_addr")" = 0 || return 1
    done
    return 0
}

debugger_processes_running() {
    for dp in /proc/[0-9]*; do
        dp_cmd=$(tr '\000' ' ' < "$dp/cmdline" 2>/dev/null || true)
        case "$dp_cmd" in *gdbserver*|gdb\ *|*/gdb\ *|*' gdb '*|gdb-multiarch*) return 0 ;; esac
    done
    return 1
}

hook_runtime_markers_present() {
    for hm in run.active transfer-started original-service-owns; do
        test -e "$HOOK_RUNTIME/$hm" && return 0
    done
    return 1
}

hook_argv_is_hook() {
    # stdin: one argument per line.  The first argument that is not an
    # interpreter (sh, busybox, qemu-*) must name the hook script, as in
    # "sh <run>/payload/runtime_hook ...".  A command line that only mentions
    # the name elsewhere ("sh -c" strings, cat/tail of the file) is no hook.
    # Kept outside any $( ) so that every POSIX shell parses the case.
    while IFS= read -r ha_arg || test -n "$ha_arg"; do
        case "${ha_arg##*/}" in
            qemu-*|busybox|toybox|sh|ash|bash|dash|mksh) continue ;;
            runtime_hook|phnix_ota_runtime_hook|phnix_ota_runtime_hook_v10|.phnix_ota_runtime_hook.new) return 0 ;;
        esac
        return 1
    done
    return 1
}

hook_process_running() {
    # Cheap pre-filter on the joined command line, then the exact check.
    for hp in /proc/[0-9]*; do
        test "${hp##*/}" = "$$" && continue
        case "$(tr '\000' ' ' 2>/dev/null < "$hp/cmdline" || true)" in *runtime_hook*) ;; *) continue ;; esac
        tr '\000' '\n' 2>/dev/null < "$hp/cmdline" | head -n 4 | hook_argv_is_hook && return 0
    done
    return 1
}

hook_runtime_stale() {
    # A marker is stale only if nothing could still own it.
    debugger_processes_running && return 1
    hook_process_running && return 1
    case "$1" in ''|*[!0-9]*) return 1 ;; esac
    test "$(awk '/^TracerPid:/ {print $2}' "/proc/$1/status" 2>/dev/null)" = 0 || return 1
    return 0
}

archive_stale_hook_runtime() {
    # Rename within /tmp (same filesystem, atomic); kept for diagnostics.
    ah_dst="$HOOK_RUNTIME.stale-$(date +%s 2>/dev/null || echo 0)-$$"
    mv "$HOOK_RUNTIME" "$ah_dst" || return 1
    printf '%s\n' "$ah_dst" > "$RUN_DIR/stale-hook-runtime-archived" 2>/dev/null || true
    return 0
}

watchdogs_stopped() {
    test -f /data/phnixIot4G.tls-lab && return 1
    for wd in $(ps | awk '$4 == "{helloworld}" {print $1}'); do
        wd_state=$(awk '/^State:/ {print $2}' "/proc/$wd/status" 2>/dev/null)
        case "$wd_state" in R|S|D|I) ;; *) return 0 ;; esac
    done
    return 1
}

foreign_run_http_running() {
    for hp in /proc/[0-9]*; do
        hp_cmd=$(tr '\000' ' ' < "$hp/cmdline" 2>/dev/null || true)
        case "$hp_cmd" in *"busybox httpd -p 127.0.0.1:8081"*"-h $RUNS/"*)
            case "$hp_cmd" in *"-h $PAYLOAD"*) ;; *) return 0 ;; esac ;;
        esac
    done
    return 1
}

service_mqtt_connected() {
    LC_ALL=C netstat -ntp 2>/dev/null | awk -v owner="$1/" '($4 ~ /:1883$/ || $5 ~ /:1883$/) && $6=="ESTABLISHED" && index($7,owner)==1 {found=1} END {exit !found}'
}

readiness_preflight() {
    # v0.5.5 DTU readiness for the next update, evaluated afresh every time
    # instead of a persisted lock. Unknown state fails closed.
    debugger_processes_running && return 140
    watchdogs_stopped && return 141
    mqtt_guard_active && return 142
    foreign_run_http_running && return 143
    SERVICE_START_IDENTITY=$(process_identity "$SERVICE_PID")
    case "$SERVICE_START_IDENTITY" in *:) return 147 ;; esac
    if test "$RESTART_SERVICE" != true; then
        # A configured restart resets RAM; wait_for_service_ready re-checks.
        service_idle_flags_ok "$SERVICE_PID" || return 144
        if test "$REQUIRE_MQTT_READY" = true && ! test -f /data/phnixIot4G.tls-lab; then
            service_mqtt_connected "$SERVICE_PID" || return 144
        fi
    fi
    ota_info_readiness; oi_rc=$?
    case "$oi_rc" in
        0) ;;
        1) log_event "preflight warning: OTA_INFO keeps a historic transfer state (offset=$oi_offset length=$oi_length); a new order overwrites it" 2>/dev/null || true ;;
        *) return "$oi_rc" ;;
    esac
    return 0
}

case "$ACTION" in
    preflight) preflight_action ;;
    run) run_action ;;
    classify) classify_action ;;
    confirm-display) confirm_display_action "$@" ;;
    recover-communication) recover_communication_action ;;
    reboot-check) reboot_check_action ;;
    reboot-complete) reboot_complete_action ;;
    ack) ack_action ;;
    cleanup) cleanup_action ;;
    *) echo "usage: $0 preflight|run|classify|ack|cleanup|confirm-display|recover-communication|reboot-check|reboot-complete RUN_ID [WIRE_VERSION]" >&2; exit 2 ;;
esac
