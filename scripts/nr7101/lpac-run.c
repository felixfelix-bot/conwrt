/*
 * lpac-run — run a command under a deadline WITHOUT leaving the modem wedged.
 *
 * Why this exists: busybox on OpenWrt 25.12.x has no `timeout`. The workaround
 * used on 2026-11-29 was `& P=$!; ...; kill -9 $P`, and SIGKILL gives lpac no
 * chance to close its logical channel. The next run then fails `euicc_init`,
 * and after enough of them the eUICC latches and refuses the load with 6985 on
 * the first APDU. This wrapper sends SIGTERM (lpac handles it), waits for a
 * grace period, and only then escalates — so a deadline never orphans a channel.
 *
 * usage: lpac-run <seconds> <cmd> [args...]
 * exit:   child's exit code; 124 on timeout (as GNU timeout does)
 *
 * Build (mipsel, OpenWrt 25.12.4 SDK):
 *   mipsel-openwrt-linux-musl-gcc -O2 -o lpac-run lpac-run.c
 */
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t term_requested = 0;

static void on_signal(int sig) {
    (void)sig;
    term_requested = 1;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <seconds> <cmd> [args...]\n", argv[0]);
        return 2;
    }

    char *end = NULL;
    errno = 0;
    long limit = strtol(argv[1], &end, 10);
    if (errno != 0 || end == argv[1] || limit < 0 || *end != '\0') {
        fprintf(stderr, "lpac-run: bad timeout '%s'\n", argv[1]);
        return 2;
    }

    pid_t child = fork();
    if (child < 0) {
        perror("lpac-run: fork");
        return 2;
    }
    if (child == 0) {
        /* Child: own process group so we can signal the whole tree. */
        setpgid(0, 0);
        execvp(argv[2], &argv[2]);
        perror("lpac-run: execvp");
        _exit(127);
    }
    setpgid(child, child);

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    const struct timespec tick = {0, 100 * 1000 * 1000}; /* 100 ms */
    long elapsed_ms = 0;
    const long limit_ms = limit * 1000;

    int status = 0;
    int timed_out = 0;
    int escalated = 0;
    long grace_ms = 0;

    for (;;) {
        pid_t r = waitpid(child, &status, WNOHANG);
        if (r == child) {
            break;
        }
        if (r < 0 && errno != EINTR) {
            perror("lpac-run: waitpid");
            return 2;
        }

        /* A signal to the wrapper is treated as a deadline: forward it. */
        if ((term_requested || elapsed_ms >= limit_ms) && !timed_out) {
            timed_out = 1;
            /* SIGTERM first: lpac's handler lets euicc_fini() close the channel. */
            kill(-child, SIGTERM);
            kill(child, SIGTERM);
        }

        if (timed_out) {
            grace_ms += 100;
            if (!escalated && grace_ms >= 5000) {
                /* Only if SIGTERM was ignored. Last resort, and loud about it. */
                fprintf(stderr,
                        "lpac-run: child ignored SIGTERM for 5s, escalating to SIGKILL "
                        "(channel may be left open)\n");
                kill(-child, SIGKILL);
                kill(child, SIGKILL);
                escalated = 1;
            }
        }

        nanosleep(&tick, NULL);
        elapsed_ms += 100;
    }

    if (WIFEXITED(status)) {
        int rc = WEXITSTATUS(status);
        if (timed_out && rc == 0) {
            /* Child finished on its own right at the deadline: not a timeout. */
            return rc;
        }
        if (timed_out) {
            fprintf(stderr, "lpac-run: timed out after %lds (%s)\n", limit, escalated ? "SIGKILL" : "SIGTERM");
            return 124;
        }
        return rc;
    }
    if (WIFSIGNALED(status)) {
        fprintf(stderr, "lpac-run: child killed by signal %d\n", WTERMSIG(status));
        return 128 + WTERMSIG(status);
    }
    return 2;
}
