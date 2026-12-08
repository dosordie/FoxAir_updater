/*
 * QEMU-user-only replacement for system(3).
 *
 * The original ARM service toggles modem GPIOs through many concurrent
 * system("echo ... > /sys/...") calls. qemu-user intermittently crashes while
 * cloning/execing those children from this multi-threaded process. Real DTU
 * hardware must never load this shim. The lab does not expose those GPIOs, so
 * hardware commands are successful no-ops. The two OTA parser file mutations
 * are reproduced with direct ARM Linux syscalls and therefore need no child.
 */

typedef unsigned int size_t;

#define ARM_NR_OPEN 5
#define ARM_NR_CLOSE 6
#define ARM_NR_UNLINK 10
#define O_WRONLY 1
#define O_CREAT 64
#define O_TRUNC 512

typedef void (*signal_handler)(int);
extern char *getenv(const char *name);
extern signal_handler signal(int number, signal_handler handler);

/* The existing QEMU GDB script suppresses the lab-only software SIGFPE.
 * Keep that explicit lab policy after debugger detach as well. Otherwise
 * identical guest arithmetic kills QEMU immediately after a valid finish,
 * and its idle watchdog changes the service identity before verification.
 * Only run_scenario_lab.sh sets this flag for the isolated TLS-lab guest;
 * physical DTUs never load this library. SIGKILL/TERM faults stay effective.
 */
__attribute__((constructor)) static void lab_signal_compat(void)
{
    const char *enabled = getenv("FOXAIR_QEMU_SIGFPE_COMPAT");
    if (enabled && enabled[0] == '1' && enabled[1] == 0)
        (void)signal(8, (signal_handler)1); /* SIGFPE, SIG_IGN */
}

static int command_is(const char *text, const char *expected)
{
    if (!text || !expected || !*expected)
        return 0;
    while (*text == ' ' || *text == '\t' || *text == '\r' || *text == '\n')
        ++text;
    while (*expected && *text == *expected) {
        ++text;
        ++expected;
    }
    if (*expected)
        return 0;
    while (*text == ' ' || *text == '\t' || *text == '\r' || *text == '\n')
        ++text;
    return *text == 0;
}

static long arm_syscall1(long number, const char *arg0)
{
    register long r0 __asm__("r0") = (long)arg0;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}

static long arm_syscall3(long number, const char *arg0, long arg1, long arg2)
{
    register long r0 __asm__("r0") = (long)arg0;
    register long r1 __asm__("r1") = arg1;
    register long r2 __asm__("r2") = arg2;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void truncate_ota_info(void)
{
    long fd = arm_syscall3(ARM_NR_OPEN, "/data/phnixIot_device_OTA_INFO",
                           O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        register long r0 __asm__("r0") = fd;
        register long r7 __asm__("r7") = ARM_NR_CLOSE;
        __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory");
    }
}

int system(const char *command)
{
    if (!command)
        return 1;
    /* Match only the two actual mutation commands found in BOTH original
     * ELFs. In particular du -h OTA_INFO is read-only and must not truncate
     * the persisted resume state when phnixIot4G starts again. */
    if (command_is(command, "rm -f /cache/phnixIot_device_OTA"))
        (void)arm_syscall1(ARM_NR_UNLINK, "/cache/phnixIot_device_OTA");
    if (command_is(command, "true > /data/phnixIot_device_OTA_INFO"))
        truncate_ota_info();
    return 0;
}
