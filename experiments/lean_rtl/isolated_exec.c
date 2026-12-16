// Linux x86-64. The parent passes trusted runtime paths and starts us with a
// clean environment, a new process group and only stdin/out/err inherited.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/landlock.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

static void check(long rc, const char *what) {
    if (rc < 0) {
        fprintf(stderr, "isolation setup failed: %s: %s\n", what, strerror(errno));
        _exit(125);
    }
}

static void limit(int resource, rlim_t value) {
    struct rlimit lim = {value, value};
    check(setrlimit(resource, &lim), "setrlimit");
}

#define FS(name) LANDLOCK_ACCESS_FS_##name
#define READ (FS(READ_FILE) | FS(READ_DIR))
#define WRITE (FS(WRITE_FILE) | FS(REMOVE_DIR) | FS(REMOVE_FILE) | FS(MAKE_DIR) | FS(MAKE_REG))
static void grant(int rules, const char *path, unsigned long long rights) {
    int fd = open(path, O_PATH | O_CLOEXEC);
    check(fd, path);
    struct stat info;
    check(fstat(fd, &info), path);
    if (!S_ISDIR(info.st_mode))
        rights &= FS(READ_FILE) | FS(WRITE_FILE) | FS(EXECUTE);
    struct landlock_path_beneath_attr attr = {.allowed_access = rights, .parent_fd = fd};
    check(syscall(SYS_landlock_add_rule, rules, LANDLOCK_RULE_PATH_BENEATH, &attr, 0), path);
    close(fd);
}

// Default deny includes sockets, IPC, ptrace, signalling, namespaces, process
// group changes, io_uring, and path mutations outside Landlock ABI 1's scope.
// Return ENOSYS for clone3 to request libc's inspectable clone fallback.
#define LOAD(field) BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, field))
#define IS(value, yes, no) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, value, yes, no)
#define RET(value) BPF_STMT(BPF_RET | BPF_K, value)
#define ALLOW(name) IS(SYS_##name, 0, 1), RET(SECCOMP_RET_ALLOW)
#define DENY RET(SECCOMP_RET_ERRNO | EPERM)
static void restrict_syscalls(int iverilog, int lean) {
    struct sock_filter code[] = {
        LOAD(arch), IS(AUDIT_ARCH_X86_64, 1, 0), RET(SECCOMP_RET_KILL_PROCESS),
        LOAD(nr),
        ALLOW(read), ALLOW(write), ALLOW(readv), ALLOW(writev), ALLOW(pread64),
        ALLOW(pwrite64), ALLOW(lseek), ALLOW(close), ALLOW(close_range),
        ALLOW(fstat), ALLOW(newfstatat), ALLOW(statx), ALLOW(access), ALLOW(faccessat),
        ALLOW(faccessat2), ALLOW(getcwd), ALLOW(getdents64), ALLOW(umask),
        // The Lean and Icarus drivers locate themselves via /proc/self/exe.
        IS(SYS_readlink, 0, 1), RET(lean || iverilog ? SECCOMP_RET_ALLOW : SECCOMP_RET_ERRNO | EPERM),
        ALLOW(eventfd2), ALLOW(epoll_create1), ALLOW(epoll_ctl), ALLOW(epoll_pwait), ALLOW(epoll_wait),
        IS(SYS_ioctl, 0, 6), LOAD(args[1]), IS(FIOCLEX, 3, 0), IS(TCGETS, 2, 0), IS(TIOCGWINSZ, 1, 0),
        DENY, RET(SECCOMP_RET_ALLOW),
        ALLOW(unlink), ALLOW(unlinkat), ALLOW(mkdir), ALLOW(mkdirat),
        ALLOW(rename), ALLOW(renameat), ALLOW(renameat2), ALLOW(fsync),
        ALLOW(dup), ALLOW(dup2), ALLOW(dup3), ALLOW(pipe2),
        ALLOW(brk), ALLOW(mmap), ALLOW(munmap), ALLOW(mprotect), ALLOW(mremap),
        ALLOW(madvise), ALLOW(arch_prctl), ALLOW(set_tid_address),
        ALLOW(set_robust_list), ALLOW(rseq), ALLOW(futex), ALLOW(sched_yield),
        ALLOW(rt_sigaction), ALLOW(rt_sigprocmask), ALLOW(rt_sigreturn),
        ALLOW(sigaltstack), ALLOW(poll), ALLOW(ppoll), ALLOW(pselect6),
        ALLOW(clock_gettime), ALLOW(clock_getres), ALLOW(clock_nanosleep), ALLOW(nanosleep),
        ALLOW(gettimeofday), ALLOW(getrusage), ALLOW(times), ALLOW(getrandom),
        ALLOW(getuid), ALLOW(getgid), ALLOW(geteuid), ALLOW(getegid),
        ALLOW(getpid), ALLOW(gettid), ALLOW(getppid), ALLOW(uname),
        ALLOW(execve), ALLOW(exit), ALLOW(exit_group), ALLOW(wait4),
        IS(SYS_clone3, 0, 1), RET(SECCOMP_RET_ERRNO | ENOSYS),
        IS(SYS_vfork, 0, 1), RET(iverilog ? SECCOMP_RET_ALLOW : SECCOMP_RET_ERRNO | EPERM),
        IS(SYS_clone, 0, 6), LOAD(args[0]),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, CLONE_PARENT | CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET | CLONE_NEWNS | CLONE_NEWUTS | CLONE_NEWIPC | CLONE_NEWCGROUP, 3, 0),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, CLONE_THREAD, 0, 1),
        RET(lean ? SECCOMP_RET_ALLOW : SECCOMP_RET_ERRNO | EPERM),
        RET(iverilog ? SECCOMP_RET_ALLOW : SECCOMP_RET_ERRNO | EPERM),
        DENY,
        IS(SYS_fcntl, 0, 5), LOAD(args[1]), IS(F_DUPFD_CLOEXEC, 2, 0),
        BPF_JUMP(BPF_JMP | BPF_JGT | BPF_K, F_SETFL, 0, 1), DENY, RET(SECCOMP_RET_ALLOW),
        IS(SYS_prlimit64, 0, 8), LOAD(args[0]), IS(0, 0, 4),
        LOAD(args[2]), IS(0, 0, 2), BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[2])+4), IS(0, 1, 0),
        DENY, RET(SECCOMP_RET_ALLOW),
        // ABI 1 has no truncate rule. Allow truncation only via a writable open.
        IS(SYS_openat, 0, 5), LOAD(args[2]),
        BPF_STMT(BPF_ALU | BPF_AND | BPF_K, O_TRUNC | O_ACCMODE),
        IS(O_TRUNC, 0, 1), DENY, RET(SECCOMP_RET_ALLOW),
        DENY,
    };
    struct sock_fprog filter = {.len = sizeof(code) / sizeof(*code), .filter = code};
    check(prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &filter), "seccomp");
}

int main(int argc, char **argv) {
    if (argc < 6) return 125;
    umask(077);
    limit(RLIMIT_CPU, atoi(argv[1]));
    limit(RLIMIT_AS, !strcmp(argv[2], "lean") ? 8ULL << 30 : 512ULL << 20);
    limit(RLIMIT_FSIZE, 8ULL << 20);
    limit(RLIMIT_CORE, 0);
    limit(RLIMIT_NOFILE, 64);
    limit(RLIMIT_NPROC, 8192);  // per real uid, including unrelated jobs
    check(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "no_new_privs");
    struct landlock_ruleset_attr attr = {.handled_access_fs = (FS(MAKE_SYM) << 1) - 1};
    int rules = syscall(SYS_landlock_create_ruleset, &attr, sizeof(attr), 0);
    check(rules, "landlock");
    grant(rules, ".", READ | WRITE);
    grant(rules, "/dev/null", FS(READ_FILE) | FS(WRITE_FILE));
    grant(rules, "/dev/urandom", FS(READ_FILE));
    grant(rules, "/etc/ld.so.cache", READ);
    grant(rules, "/lib64/ld-linux-x86-64.so.2", READ | FS(EXECUTE));
    grant(rules, "/usr/lib/x86_64-linux-gnu", READ);
    int i = 3;
    for (; i < argc && strcmp(argv[i], "--"); i++)
        grant(rules, argv[i]+1, READ | (argv[i][0] == 'x' ? FS(EXECUTE) : 0));
    if (++i >= argc) return 125;
    grant(rules, argv[i], READ | FS(EXECUTE));
    check(syscall(SYS_landlock_restrict_self, rules, 0), "landlock_restrict_self");
    close(rules);
    restrict_syscalls(!strcmp(argv[2], "iverilog"), !strcmp(argv[2], "lean"));
    execv(argv[i], argv+i);
    check(-1, "execv");
}
