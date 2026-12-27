# Offline mode, runtime hook part. NOT a standalone script: offline.py inserts
# it into a copy of the V1.2 runtime hook. The regular hook never contains it.
#
# Without mobile service the V1.2 service never reaches the MQTT yield loop at
# 0x1fe40. Its cloud thread (aliMqtt_handle_thread) then waits in one of these
# loops, each entered right after a sleep() with r0-r3/lr dead:
#   0x1fc74  no network registration (sleep 5)
#   0x1fce0  IMEI not read yet (sleep 1)
#   0x1fd78  registered, but no cloud credentials, i.e. no data (sleep 5)
#   0x1fdd0  credentials, but no MQTT connection (sleep 3)
# After the injected 0033 parser call the thread continues at 0x1fe40 instead.
# While *(int *)0x936a8 is 0 (MQTT never came up) that loop only sleeps, so the
# thread stays parked there and cannot start HTTP or MQTT work mid-transfer.

offline_wait_for_yield() {
    # $1: gdb condition that must hold at the yield point. Never resumes from
    # an address with an active breakpoint: the DTU's gdbserver 7.8.1 has a
    # suspected ARM step-over deadlock (Issue #71). The second set sits on the
    # sleep/yield calls inside the same loops.
    if test -f /data/phnixIot4G.tls-lab; then
        # Lab only: qemu-user starts at the program entry. Stops while the
        # service still creates its threads can lose breakpoints or crash
        # QEMU, so first run to the point where the ProductKey was stored.
        # The lab seeded the idle values for the checks before the hook;
        # clear them, so the service really reads the ProductKey.
        printf '%s\n' 'set {unsigned char}0x94eb8 = 0' 'set {unsigned short}0x98903 = 0' \
            'set {unsigned char}0x98a94 = 0' 'tbreak *0x146e4' 'continue'
    fi
    cat <<GDBEOF
break *0x1fc74
set \$offline_y1 = \$bpnum
break *0x1fce0
set \$offline_y2 = \$bpnum
break *0x1fd78
set \$offline_y3 = \$bpnum
break *0x1fdd0
set \$offline_y4 = \$bpnum
break *0x1fe40
set \$offline_y5 = \$bpnum
break *0x1fc70
set \$offline_s1 = \$bpnum
break *0x1fcdc
set \$offline_s2 = \$bpnum
break *0x1fd34
set \$offline_s3 = \$bpnum
break *0x1fd74
set \$offline_s4 = \$bpnum
break *0x1fdcc
set \$offline_s5 = \$bpnum
break *0x1fe70
set \$offline_s6 = \$bpnum
break *0x1fe98
set \$offline_s7 = \$bpnum
disable \$offline_s1 \$offline_s2 \$offline_s3 \$offline_s4 \$offline_s5 \$offline_s6 \$offline_s7
set \$offline_ready = 0
set \$offline_tries = 0
while \$offline_ready == 0 && \$offline_tries < 60
  continue
  set \$offline_tries = \$offline_tries + 1
  if \$pc == 0x1fc74 || \$pc == 0x1fce0 || \$pc == 0x1fd78 || \$pc == 0x1fdd0 || \$pc == 0x1fe40
    if $1
      set \$offline_ready = 1
    else
      disable \$offline_y1 \$offline_y2 \$offline_y3 \$offline_y4 \$offline_y5
      enable \$offline_s1 \$offline_s2 \$offline_s3 \$offline_s4 \$offline_s5 \$offline_s6 \$offline_s7
      continue
      disable \$offline_s1 \$offline_s2 \$offline_s3 \$offline_s4 \$offline_s5 \$offline_s6 \$offline_s7
      enable \$offline_y1 \$offline_y2 \$offline_y3 \$offline_y4 \$offline_y5
    end
  end
end
delete
printf "PHNIX offline yield ready=%u tries=%u pc=0x%x uart=%u step=%u run=%u\n", \$offline_ready, \$offline_tries, \$pc, *(unsigned int *)0x930dc, *(unsigned char *)0x98a94, *(unsigned char *)0x98903
GDBEOF
}

offline_enable_ota_state() {
    # dtu_upgrade_pro() returns at once unless dtu_run_step is 11, and nobody
    # sets 11 without MQTT. 0x9892c counts seconds without cloud; above 1800
    # the service reboots the DTU.
    cat <<GDBEOF
set {unsigned char}0x98903 = 11
set {unsigned int}0x9892c = 0
GDBEOF
}

offline_start_to_first_c36e() {
    if test "$RESUME_MODE" = 1; then
        printf '%s\n' "shell echo '{\"phase\":\"resume-wait-mainboard\",\"terminal\":false}' > $STATUS.new && mv $STATUS.new $STATUS"
        # ProductKey read (0x94eb8) and run step 5/7/11: the restarted service
        # has finished its own UART initialization.
        offline_wait_for_yield '*(unsigned char *)0x94eb8 != 0 && (*(unsigned char *)0x98903 == 5 || *(unsigned char *)0x98903 == 7 || *(unsigned char *)0x98903 == 11)'
        cat <<GDBEOF
if \$offline_ready == 0
  shell echo '{"phase":"offline-resume-not-ready","terminal":false,"recovery_required":true}' > $STATUS.new && mv $STATUS.new $STATUS
  detach
  quit
end
GDBEOF
        offline_enable_ota_state
        cat <<GDBEOF
set \$pc = 0x1fe40
break *0x1ba04
continue
GDBEOF
        return 0
    fi
    JSON=$(tr -d '\r\n' < "$COMMAND")
    ESCAPED=$(printf '%s' "$JSON" | sed 's/\\/\\\\/g; s/"/\\"/g')
    printf '%s\n' "shell echo '{\"phase\":\"waiting-for-yield-loop\",\"terminal\":false}' > $STATUS.new && mv $STATUS.new $STATUS"
    offline_wait_for_yield '*(unsigned int *)0x930dc == 0 && *(unsigned char *)0x98a94 == 12 && *(unsigned char *)0x94eb8 != 0 && (*(unsigned char *)0x98903 == 5 || *(unsigned char *)0x98903 == 7 || *(unsigned char *)0x98903 == 11)'
    cat <<GDBEOF
if \$offline_ready == 0
  shell echo '{"phase":"precondition-rejected","terminal":true,"armed":false,"active":false,"recovery_required":false}' > $STATUS.new && mv $STATUS.new $STATUS
  shell touch $SAFE_TO_CLEAN
  detach
  quit
end
GDBEOF
    offline_enable_ota_state
    cat <<GDBEOF
set {char[512]} 0x94ab4 = "$ESCAPED"
shell touch $INJECTION_STARTED
shell echo '{"phase":"parser-injection","terminal":false,"armed":true,"active":false}' > $STATUS.new && mv $STATUS.new $STATUS
set \$r0 = 0x94ab4
set \$lr = 0x1fe40
set \$pc = 0x19958
break *0x1c4bc
continue
printf "PHNIX post-parser pc=0x%x\n", \$pc
if \$pc != 0x1c4bc
  shell echo '{"phase":"parser-rejected","terminal":true,"armed":false,"active":false,"c350_sent":false,"recovery_required":false}' > $STATUS.new && mv $STATUS.new $STATUS
  shell $0 _restore-state --status $STATUS
  detach
  quit
end
shell echo '{"phase":"c350","terminal":false,"c350_sent":true}' > $STATUS.new && mv $STATUS.new $STATUS
delete
break *0x1ba04
continue
GDBEOF
}
