/* SPDX-License-Identifier: Apache-2.0 */
/* Fixed-path Android quarantine helper. Build this source with the Android NDK.
 * The caller must pin the verified binary, target transport, build and user 0.
 * The prepare command can create only the fixed quarantine directory.
 * Test roots are available only for synthetic non-Android host tests.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#if defined(__ANDROID__) && (defined(AQ_TEST_ROOT) || defined(AQ_TEST_INSTALL_ROOT))
#error The test storage root is forbidden in an Android build
#endif
#if !defined(SYS_renameat2) && defined(__NR_renameat2)
#define SYS_renameat2 __NR_renameat2
#endif
#ifndef RENAME_NOREPLACE
#define RENAME_NOREPLACE (1U << 0)
#endif

#define DIR_FLAGS (O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
#define MAX_FILE_BYTES (256 * 1024 * 1024)

static int report(const char *message) {
    puts(message);
    return 0;
}

#if !defined(AQ_TEST_ROOT) || !defined(AQ_TEST_INSTALL_ROOT)
static int open_fixed_root(const char *const *parts, size_t count, int flags) {
    int current = open("/", flags);
    for (size_t i = 0; current >= 0 && i < count; ++i) {
        int next = openat(current, parts[i], flags);
        int error = errno;
        close(current);
        errno = error;
        current = next;
    }
    return current;
}
#endif

static int open_storage(void) {
#ifdef AQ_TEST_ROOT
    return open(AQ_TEST_ROOT, DIR_FLAGS);
#else
    const char *parts[] = {"storage", "emulated", "0"};
    /* Some Android mounts grant search but not listing on the ancestors.
     * Keep each component pinned and reject links, including the final one. */
    return open_fixed_root(parts, sizeof(parts) / sizeof(parts[0]), DIR_FLAGS | O_PATH);
#endif
}

static int lowercase_hex(unsigned char byte) {
    return (byte >= '0' && byte <= '9') || (byte >= 'a' && byte <= 'f');
}

static int exact_hex(const char *value, size_t length) {
    if (strlen(value) != length) return 0;
    for (size_t i = 0; i < length; ++i) {
        if (!lowercase_hex((unsigned char)value[i])) return 0;
    }
    return 1;
}

static int location(const char *scope, const char *name) {
    size_t size = strlen(name);
    if (strcmp(scope, "quarantine") == 0) return exact_hex(name, 32) ? 1 : -1;
    if (strcmp(scope, "downloads") != 0 || !size || size > 255 || name[0] == '.') return -1;
    for (size_t i = 0; i < size; ++i) {
        unsigned char byte = (unsigned char)name[i];
        if (byte < 32 || byte == 127 || byte == '/' || byte == '\\') return -1;
    }
    return 0;
}

static int same_inode(const struct stat *first, const struct stat *second) {
    return first->st_dev == second->st_dev && first->st_ino == second->st_ino;
}

static int same_file(const struct stat *first, const struct stat *second) {
    return same_inode(first, second) && first->st_mode == second->st_mode && first->st_size == second->st_size &&
           first->st_mtim.tv_sec == second->st_mtim.tv_sec && first->st_mtim.tv_nsec == second->st_mtim.tv_nsec;
}

static int same_stamp(const struct stat *first, const struct stat *second) {
    return same_file(first, second) && first->st_ctim.tv_sec == second->st_ctim.tv_sec &&
           first->st_ctim.tv_nsec == second->st_ctim.tv_nsec;
}

static int same_directory(int root, const char *name, int expected_fd) {
    struct stat expected, current;
    return fstat(expected_fd, &expected) == 0 && fstatat(root, name, &current, AT_SYMLINK_NOFOLLOW) == 0 &&
           S_ISDIR(current.st_mode) && same_inode(&expected, &current);
}

static int roots_unchanged(const int dirs[2]) {
    int root = open_storage();
    if (root < 0) return 0;
    int current = same_directory(root, "Download", dirs[0]) &&
                  same_directory(root, ".androbolic-quarantine", dirs[1]);
    close(root);
    return current;
}

static ssize_t read_retry(int fd, void *data, size_t size) {
    ssize_t result;
    do { result = read(fd, data, size); } while (result < 0 && errno == EINTR);
    return result;
}

static int write_all(int fd, const unsigned char *data, size_t size) {
    while (size) {
        ssize_t sent = write(fd, data, size);
        if (sent < 0 && errno == EINTR) continue;
        if (sent <= 0) return 0;
        data += sent;
        size -= (size_t)sent;
    }
    return 1;
}

static int feed_hash(int input, int output, off_t remaining) {
    unsigned char buffer[32768];
    while (remaining > 0) {
        size_t size = remaining < (off_t)sizeof(buffer) ? (size_t)remaining : sizeof(buffer);
        ssize_t count = read_retry(input, buffer, size);
        if (count <= 0 || !write_all(output, buffer, (size_t)count)) return 0;
        remaining -= count;
    }
    return read_retry(input, buffer, 1) == 0;
}

static void hash_worker(const int feed[2], const int reply[2]) {
    if (dup2(feed[0], STDIN_FILENO) < 0 || dup2(reply[1], STDOUT_FILENO) < 0) _exit(127);
    if (feed[0] > STDERR_FILENO) close(feed[0]);
    if (feed[1] > STDERR_FILENO) close(feed[1]);
    if (reply[0] > STDERR_FILENO) close(reply[0]);
    if (reply[1] > STDERR_FILENO) close(reply[1]);
#ifdef __ANDROID__
    execl("/system/bin/toybox", "toybox", "sha256sum", (char *)NULL);
#else
    execl("/usr/bin/sha256sum", "sha256sum", (char *)NULL);
#endif
    _exit(127);
}

static int file_digest(int input, off_t size, char digest[65]) {
    int feed[2], reply[2];
    if (pipe(feed) != 0) return 0;
    if (pipe(reply) != 0) {
        close(feed[0]);
        close(feed[1]);
        return 0;
    }
    pid_t worker = fork();
    if (worker == 0) hash_worker(feed, reply);
    close(feed[0]);
    close(reply[1]);
    int complete = worker > 0 && feed_hash(input, feed[1], size);
    close(feed[1]);
    char response[80];
    size_t received = 0;
    while (complete && received < sizeof(response)) {
        ssize_t got = read_retry(reply[0], response + received, sizeof(response) - received);
        if (got < 0) complete = 0;
        if (got <= 0) break;
        received += (size_t)got;
    }
    close(reply[0]);
    if (worker < 0) return 0;
    int status;
    pid_t reaped;
    do { reaped = waitpid(worker, &status, 0); } while (reaped < 0 && errno == EINTR);
    /* Toybox and GNU print different numbers of spaces before stdin's "-". */
    int formatted = (received == 67 && memcmp(response + 64, " -\n", 3) == 0) ||
                    (received == 68 && memcmp(response + 64, "  -\n", 4) == 0);
    if (!complete || reaped != worker || !WIFEXITED(status) || WEXITSTATUS(status) != 0 || !formatted) return 0;
    for (size_t i = 0; i < 64; ++i) {
        if (!lowercase_hex((unsigned char)response[i])) return 0;
    }
    memcpy(digest, response, 64);
    digest[64] = '\0';
    return 1;
}

static int print_stamp(const int dirs[2], int scope, const char *name) {
    struct stat named, opened, after;
    int dir = dirs[scope];
    if (fstatat(dir, name, &named, AT_SYMLINK_NOFOLLOW) != 0) {
        return report(errno == ENOENT && roots_unchanged(dirs) ? "AQ1 MISSING" : "AQ1 ERROR UNAVAILABLE");
    }
    if (!S_ISREG(named.st_mode) || named.st_size < 0 || named.st_size > MAX_FILE_BYTES) {
        return report("AQ1 ERROR UNSAFE");
    }
    int file = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (file < 0) return report("AQ1 ERROR UNAVAILABLE");
    char digest[65];
    int stable = fstat(file, &opened) == 0 && same_stamp(&named, &opened) &&
                 file_digest(file, opened.st_size, digest) && fstat(file, &after) == 0 &&
                 fstatat(dir, name, &named, AT_SYMLINK_NOFOLLOW) == 0 && same_stamp(&opened, &after) &&
                 same_stamp(&opened, &named) && roots_unchanged(dirs);
    close(file);
    if (!stable) return report("AQ1 ERROR CHANGED");
    printf("AQ1 STAMP %ju %jd %ld %ju %s\n", (uintmax_t)opened.st_ino, (intmax_t)opened.st_mtim.tv_sec,
           opened.st_mtim.tv_nsec, (uintmax_t)opened.st_size, digest);
    return 0;
}

static int move_file(const int dirs[2], int from, const char *source, int to, const char *destination) {
#ifdef SYS_renameat2
    struct stat before, after;
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    if (fstatat(dirs[from], source, &before, AT_SYMLINK_NOFOLLOW) != 0) return report("AQ1 ERROR UNAVAILABLE");
    if (!S_ISREG(before.st_mode) || before.st_size < 0 || before.st_size > MAX_FILE_BYTES) {
        return report("AQ1 ERROR UNSAFE");
    }
    /* Directory FDs are pinned. The kernel checks the destination for collision.
     * The source is still a pathname, so a replacement race can move a different
     * entry. Verification flags that outcome for the existing receipt workflow.
     */
    if (syscall(SYS_renameat2, dirs[from], source, dirs[to], destination, (unsigned int)RENAME_NOREPLACE) != 0) {
        if (errno == EEXIST) return report("AQ1 ERROR COLLISION");
        if (errno == ENOSYS || errno == EINVAL || errno == EOPNOTSUPP || errno == EXDEV) {
            return report("AQ1 ERROR UNSUPPORTED");
        }
        return report("AQ1 ERROR FAILED");
    }
    if (fstatat(dirs[to], destination, &after, AT_SYMLINK_NOFOLLOW) != 0 || !same_file(&before, &after) ||
        fstatat(dirs[from], source, &after, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT || !roots_unchanged(dirs)) {
        return report("AQ1 ERROR CHANGED");
    }
    return report("AQ1 MOVED");
#else
    (void)dirs;
    (void)from;
    (void)source;
    (void)to;
    (void)destination;
    return report("AQ1 ERROR UNSUPPORTED");
#endif
}

/* The fallback is split into copy and removal. The caller must commit the
 * destination's exact stamp before it can request removal of the source. */
static int named_unchanged(int dir, const char *name, const struct stat *expected) {
    struct stat named;
    return fstatat(dir, name, &named, AT_SYMLINK_NOFOLLOW) == 0 && same_stamp(expected, &named);
}

static int open_expected(int dir, const char *name, char *const stamp[5], struct stat *saved) {
    int fd = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return -1;
    char actual[4][32], digest[65];
    struct stat after;
    if (fstat(fd, saved) == 0 && S_ISREG(saved->st_mode) &&
        saved->st_size >= 0 && saved->st_size <= MAX_FILE_BYTES) {
        snprintf(actual[0], sizeof(actual[0]), "%ju", (uintmax_t)saved->st_ino);
        snprintf(actual[1], sizeof(actual[1]), "%jd", (intmax_t)saved->st_mtim.tv_sec);
        snprintf(actual[2], sizeof(actual[2]), "%ld", saved->st_mtim.tv_nsec);
        snprintf(actual[3], sizeof(actual[3]), "%ju", (uintmax_t)saved->st_size);
        if (!strcmp(actual[0], stamp[0]) && !strcmp(actual[1], stamp[1]) &&
            !strcmp(actual[2], stamp[2]) && !strcmp(actual[3], stamp[3]) &&
            exact_hex(stamp[4], 64) && file_digest(fd, saved->st_size, digest) &&
            !strcmp(digest, stamp[4]) && fstat(fd, &after) == 0 && same_stamp(saved, &after) &&
            named_unchanged(dir, name, saved)) {
            return fd;
        }
    }
    close(fd);
    return -1;
}

static int read_exact_bytes(int fd, unsigned char *buffer, size_t count) {
    while (count != 0) {
        ssize_t got = read_retry(fd, buffer, count);
        if (got <= 0) return 0;
        buffer += got;
        count -= (size_t)got;
    }
    return 1;
}

static int matching_prefix(int source, int destination, off_t length) {
    unsigned char first[8192], second[8192];
    while (length > 0) {
        size_t count = length < (off_t)sizeof(first) ? (size_t)length : sizeof(first);
        if (!read_exact_bytes(source, first, count) || !read_exact_bytes(destination, second, count) ||
            memcmp(first, second, count) != 0) return 0;
        length -= (off_t)count;
    }
    return 1;
}

#define RESERVATION_SIZE 64

static size_t reservation_marker(char marker[RESERVATION_SIZE], int from,
                                 const char *source, const char *destination) {
    return (size_t)snprintf(marker, RESERVATION_SIZE, "AQ1 reservation %s %d\n",
                            from == 1 ? source : destination, from);
}

static int is_reservation(int fd, const struct stat *info, int from,
                          const char *source, const char *destination) {
    char marker[RESERVATION_SIZE], observed[RESERVATION_SIZE];
    size_t length = reservation_marker(marker, from, source, destination);
    return S_ISREG(info->st_mode) && info->st_size == (off_t)length &&
           pread(fd, observed, length, 0) == (ssize_t)length &&
           memcmp(marker, observed, length) == 0;
}

static int reserve_copy(const int dirs[2], int from, const char *source, int to, const char *destination,
                        char *const expected[5], int probe) {
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    struct stat before, file;
    int input = open_expected(dirs[from], source, expected, &before);
    if (input < 0) return report("AQ1 ERROR CHANGED");
    close(input);
    int flags = O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC |
                (probe ? O_RDONLY : O_RDWR | O_CREAT | O_EXCL);
    int output = openat(dirs[to], destination, flags, 0600);
    if (output < 0) return report(errno == EEXIST ? "AQ1 ERROR COLLISION" : "AQ1 ERROR FAILED");
    char marker[RESERVATION_SIZE];
    size_t length = reservation_marker(marker, from, source, destination);
    /* A full volume can stop even the first marker write. Only the creator
     * has an O_EXCL descriptor. Verify its exact short write before clearing
     * our prefix and returning the inode for the normal resume/cancel path.
     * A later probe must never claim an empty or partially marked file. */
    int empty = 0;
    if (!probe) {
        ssize_t sent;
        do { sent = write(output, marker, length); } while (sent < 0 && errno == EINTR);
        if (sent < 0 && (errno == ENOSPC || errno == EDQUOT || errno == EFBIG)) sent = 0;
        if (sent >= 0 && (size_t)sent < length) {
            char prefix[RESERVATION_SIZE];
            empty = fstat(output, &file) == 0 && S_ISREG(file.st_mode) && file.st_size == sent &&
                    pread(output, prefix, (size_t)sent, 0) == sent && !memcmp(marker, prefix, (size_t)sent) &&
                    named_unchanged(dirs[to], destination, &file) && named_unchanged(dirs[from], source, &before) &&
                    roots_unchanged(dirs) && (sent == 0 || ftruncate(output, 0) == 0);
        }
    }
    int ready = fstat(output, &file) == 0 &&
                ((empty && file.st_size == 0) || is_reservation(output, &file, from, source, destination)) &&
                (probe || (fsync(output) == 0 && fsync(dirs[to]) == 0)) &&
                named_unchanged(dirs[to], destination, &file) &&
                named_unchanged(dirs[from], source, &before) && roots_unchanged(dirs);
    close(output);
    if (!ready) return report("AQ1 ERROR CHANGED");
    printf("AQ1 RESERVED %ju\n", (uintmax_t)file.st_ino);
    return 0;
}

static int copy_file(const int dirs[2], int from, const char *source, int to, const char *destination,
                     char *const expected[5], const char *reservation) {
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    struct stat before, opened, copied, after;
    int input = open_expected(dirs[from], source, expected, &before);
    if (input < 0) return report("AQ1 ERROR CHANGED");
    int flags = O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC;
    if (!reservation) flags |= O_CREAT | O_EXCL;
    int output = openat(dirs[to], destination, flags, 0600);
    if (output < 0) return report(errno == EEXIST ? "AQ1 ERROR COLLISION" : "AQ1 ERROR FAILED");
    char inode[32];
    int pinned = fstat(output, &opened) == 0 && S_ISREG(opened.st_mode);
    if (pinned && reservation) {
        snprintf(inode, sizeof(inode), "%ju", (uintmax_t)opened.st_ino);
        pinned = strcmp(inode, reservation) == 0;
        if (pinned && is_reservation(output, &opened, from, source, destination)) {
            pinned = named_unchanged(dirs[to], destination, &opened) &&
                     ftruncate(output, 0) == 0 && fstat(output, &opened) == 0;
        }
    }
    struct timespec times[2] = {{.tv_nsec = UTIME_OMIT}, before.st_mtim};
    char digest[65];
    int verified = pinned && opened.st_size >= 0 && opened.st_size <= before.st_size &&
                   lseek(input, 0, SEEK_SET) == 0 &&
                   matching_prefix(input, output, opened.st_size) &&
                   named_unchanged(dirs[to], destination, &opened) &&
                   feed_hash(input, output, before.st_size - opened.st_size) &&
                   futimens(output, times) == 0 && fsync(output) == 0 &&
                   fstat(output, &copied) == 0 && copied.st_size == before.st_size &&
                   copied.st_mtim.tv_sec == before.st_mtim.tv_sec &&
                   copied.st_mtim.tv_nsec == before.st_mtim.tv_nsec &&
                   lseek(output, 0, SEEK_SET) == 0 && file_digest(output, copied.st_size, digest) &&
                   !strcmp(digest, expected[4]) && fstat(output, &after) == 0 && same_stamp(&copied, &after) &&
                   named_unchanged(dirs[to], destination, &copied) &&
                   named_unchanged(dirs[from], source, &before) && roots_unchanged(dirs);
    close(input);
    close(output);
    if (!verified) return report("AQ1 ERROR CHANGED");
    printf("AQ1 STAMP %ju %jd %ld %ju %s\n", (uintmax_t)copied.st_ino, (intmax_t)copied.st_mtim.tv_sec,
           copied.st_mtim.tv_nsec, (uintmax_t)copied.st_size, digest);
    return 0;
}

#define HOLD_SIZE (sizeof(".retired--") + 32 + 1)

static void hold_name(char name[HOLD_SIZE], const char *receipt, int from) {
    snprintf(name, HOLD_SIZE, ".retired-%s-%d", receipt, from);
}

static int recovery_clean(int directory, const char *receipt) {
    for (int scope = 0; scope < 2; ++scope) {
        struct stat entry;
        char hold[HOLD_SIZE];
        hold_name(hold, receipt, scope);
        if (fstatat(directory, hold, &entry, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
            return report("AQ1 HOLD PRESENT");
        }
    }
    return report("AQ1 CLEAN");
}

static int finish_retirement(const int dirs[2], int from, const char *source, int to, const char *destination,
                             char *const expected[5], char *const survivor[5]) {
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    for (size_t field = 1; field < 5; ++field) {
        if (strcmp(expected[field], survivor[field])) return report("AQ1 ERROR UNSAFE");
    }
    char hold[HOLD_SIZE];
    hold_name(hold, from == 1 ? source : destination, from);
    int holder = openat(dirs[1], hold, DIR_FLAGS);
    if (holder < 0) return report(errno == ENOENT ? "AQ1 REMOVED" : "AQ1 ERROR RETAINED");
    struct stat copy, retired;
    int other = open_expected(dirs[to], destination, survivor, &copy);
    int removed = 0;
    if (other >= 0 && same_directory(dirs[1], hold, holder) && fsync(dirs[to]) == 0 &&
        named_unchanged(dirs[to], destination, &copy) && roots_unchanged(dirs)) {
        int held = open_expected(holder, "source", expected, &retired);
        if (held >= 0) {
            if (!same_inode(&retired, &copy) && fsync(dirs[from]) == 0 && fsync(holder) == 0 &&
                named_unchanged(holder, "source", &retired) &&
                named_unchanged(dirs[to], destination, &copy) &&
                same_directory(dirs[1], hold, holder) && roots_unchanged(dirs)) {
                unlinkat(holder, "source", 0);
            }
            close(held);
        }
        /* rmdir fails closed for an unverified file or any other directory entry. */
        removed = same_directory(dirs[1], hold, holder) &&
                  unlinkat(dirs[1], hold, AT_REMOVEDIR) == 0 && fsync(dirs[1]) == 0;
    }
    if (other >= 0) close(other);
    close(holder);
    return report(removed ? "AQ1 REMOVED" : "AQ1 ERROR RETAINED");
}

/* A replacement that races the rename remains in the private hold instead
 * of being unlinked. Sync the verified destination before moving the source. */
static int retire_source(const int dirs[2], int from, const char *source, int to, const char *destination,
                         const struct stat *before, const struct stat *copy, int defer) {
    char hold[HOLD_SIZE];
    hold_name(hold, from == 1 ? source : destination, from);
    if (fsync(dirs[to]) != 0 || !named_unchanged(dirs[to], destination, copy)) {
        return report("AQ1 ERROR FAILED");
    }
    if (mkdirat(dirs[1], hold, 0700) != 0) {
        return report(errno == EEXIST ? "AQ1 ERROR COLLISION" : "AQ1 ERROR FAILED");
    }
    int holder = openat(dirs[1], hold, DIR_FLAGS);
    if (holder < 0) return report("AQ1 ERROR FAILED");
    struct stat retired;
    int moved = same_directory(dirs[1], hold, holder) && roots_unchanged(dirs) &&
                named_unchanged(dirs[from], source, before) &&
                renameat(dirs[from], source, holder, "source") == 0;
    int verified = moved && fstatat(holder, "source", &retired, AT_SYMLINK_NOFOLLOW) == 0 &&
                   same_file(before, &retired) && named_unchanged(dirs[to], destination, copy) &&
                   same_directory(dirs[1], hold, holder) && roots_unchanged(dirs) &&
                   fsync(dirs[from]) == 0 && fsync(holder) == 0 && fsync(dirs[1]) == 0;
    if (verified && defer) {
        close(holder);
        return report("AQ1 RETIRED");
    }
    int removed = verified && unlinkat(holder, "source", 0) == 0;
    if (removed || !moved) {
        int cleared = same_directory(dirs[1], hold, holder) &&
                      unlinkat(dirs[1], hold, AT_REMOVEDIR) == 0 && fsync(dirs[1]) == 0;
        removed = removed && cleared;
    }
    close(holder);
    if (removed) return report("AQ1 REMOVED");
    return report(moved ? "AQ1 ERROR RETAINED" : "AQ1 ERROR CHANGED");
}

/* Cancel only a receipt-owned, incomplete forward copy. The Downloads file
 * remains the authoritative copy. A retry may find the partial file in the
 * retirement directory if the helper stopped between rename and unlink. */
static int cancel_copy(const int dirs[2], const char *source, const char *receipt,
                       char *const expected[5], const char *reservation) {
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    struct stat original, partial, entry;
    int input = open_expected(dirs[0], source, expected, &original);
    if (input < 0) return report("AQ1 ERROR CHANGED");
    char hold[HOLD_SIZE], inode[32];
    hold_name(hold, receipt, 1);
    int holder = openat(dirs[1], hold, DIR_FLAGS);
    int absent = holder < 0 && errno == ENOENT;
    int result = 0;
    int directory = holder >= 0 ? holder : dirs[1];
    const char *name = holder >= 0 ? "source" : receipt;
    if (holder < 0 && !absent) goto done;
    if (holder >= 0) {
        if (fstatat(dirs[1], receipt, &entry, AT_SYMLINK_NOFOLLOW) == 0) {
            /* A previous attempt may have stopped between mkdir and rename.
             * AT_REMOVEDIR refuses any directory that contains a retained file. */
            if (!roots_unchanged(dirs) || !same_directory(dirs[1], hold, holder) ||
                unlinkat(dirs[1], hold, AT_REMOVEDIR) != 0 || fsync(dirs[1]) != 0) goto done;
            close(holder);
            holder = -1;
            directory = dirs[1];
            name = receipt;
        } else if (errno != ENOENT) {
            goto done;
        }
    }
    int file = openat(directory, name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (file < 0) {
        result = errno == ENOENT;
    } else {
        if (fstat(file, &partial) == 0 && S_ISREG(partial.st_mode) && !same_inode(&original, &partial)) {
            snprintf(inode, sizeof(inode), "%ju", (uintmax_t)partial.st_ino);
            result = !strcmp(inode, reservation) && partial.st_size >= 0 &&
                     (is_reservation(file, &partial, 0, source, receipt) ||
                      (partial.st_size < original.st_size && lseek(input, 0, SEEK_SET) == 0 &&
                       matching_prefix(input, file, partial.st_size))) &&
                     named_unchanged(directory, name, &partial) && named_unchanged(dirs[0], source, &original) &&
                     roots_unchanged(dirs);
        }
        close(file);
        if (result && holder < 0) {
            close(input);
            return retire_source(dirs, 1, receipt, 0, source, &partial, &original, 0);
        }
        if (result) {
            result = same_directory(dirs[1], hold, holder) && fsync(dirs[0]) == 0 &&
                     named_unchanged(holder, name, &partial) && named_unchanged(dirs[0], source, &original) &&
                     roots_unchanged(dirs) && unlinkat(holder, name, 0) == 0;
        }
    }
    if (result && holder >= 0) {
        result = same_directory(dirs[1], hold, holder) && fsync(holder) == 0 &&
                 unlinkat(dirs[1], hold, AT_REMOVEDIR) == 0 && fsync(dirs[1]) == 0;
    }
done:
    if (holder >= 0) close(holder);
    close(input);
    return report(result ? "AQ1 REMOVED" : "AQ1 ERROR CHANGED");
}

static int remove_copy(const int dirs[2], int from, const char *source, int to, const char *destination,
                       char *const expected[5], char *const survivor[5], int defer) {
    if (!roots_unchanged(dirs)) return report("AQ1 ERROR UNSAFE");
    for (size_t field = 1; field < 5; ++field) {
        if (strcmp(expected[field], survivor[field])) return report("AQ1 ERROR UNSAFE");
    }
    struct stat before, copy;
    int input = open_expected(dirs[from], source, expected, &before);
    if (input < 0) return report("AQ1 ERROR CHANGED");
    int other = open_expected(dirs[to], destination, survivor, &copy);
    int verified = other >= 0 && !same_inode(&before, &copy) && roots_unchanged(dirs) &&
                   named_unchanged(dirs[to], destination, &copy) &&
                   named_unchanged(dirs[from], source, &before);
    int result = verified ? retire_source(dirs, from, source, to, destination, &before, &copy, defer)
                          : report("AQ1 ERROR CHANGED");
    close(input);
    if (other >= 0) close(other);
    return result;
}

/* Android's shell cannot hard-link files. Publish the exact staged executable
 * via renameat2, which leaves an existing destination intact even on collision. */
static int publish_helper(const char *session, const char *checksum) {
#ifdef SYS_renameat2
    if (!exact_hex(session, 32) || !exact_hex(checksum, 64)) return report("AQ1 ERROR UNSAFE");
    char stage[sizeof(".androbolic-quarantine-") + 32];
    char name[sizeof("androbolic-quarantine-") + 64];
    snprintf(stage, sizeof(stage), ".androbolic-quarantine-%s", session);
    snprintf(name, sizeof(name), "androbolic-quarantine-%s", checksum);
#ifdef AQ_TEST_INSTALL_ROOT
    int root = open(AQ_TEST_INSTALL_ROOT, DIR_FLAGS);
#else
    const char *parts[] = {"data", "local", "tmp"};
    int root = open_fixed_root(parts, sizeof(parts) / sizeof(parts[0]), DIR_FLAGS | O_PATH);
#endif
    if (root < 0) return report("AQ1 ERROR UNAVAILABLE");
    int staged = openat(root, stage, DIR_FLAGS);
    struct stat candidate, executable, published;
    if (staged < 0 || fstatat(staged, name, &candidate, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISREG(candidate.st_mode) || (candidate.st_mode & 0777) != 0500 ||
        stat("/proc/self/exe", &executable) != 0 || !same_file(&candidate, &executable)) {
        return report("AQ1 ERROR UNSAFE");
    }
    if (syscall(SYS_renameat2, staged, name, root, name, (unsigned int)RENAME_NOREPLACE) != 0) {
        return report(errno == EEXIST ? "AQ1 ERROR COLLISION" : "AQ1 ERROR FAILED");
    }
    return report(fstatat(root, name, &published, AT_SYMLINK_NOFOLLOW) == 0 &&
                  same_file(&candidate, &published) ? "AQ1 PUBLISHED" : "AQ1 ERROR CHANGED");
#else
    (void)session;
    (void)checksum;
    return report("AQ1 ERROR UNSUPPORTED");
#endif
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "version") == 0) return report("AQ1 READY");
    if (argc == 2 && strcmp(argv[1], "cancel-version") == 0) return report("AQ1 CANCEL");
    if (argc == 2 && strcmp(argv[1], "recovery-version") == 0) return report("AQ1 RECOVERY");
    if (argc == 4 && strcmp(argv[1], "publish") == 0) return publish_helper(argv[2], argv[3]);
    int prepare = argc == 2 && strcmp(argv[1], "prepare") == 0;
    int stamp = argc == 4 && strcmp(argv[1], "stamp") == 0;
    int rename = argc == 6 && strcmp(argv[1], "rename") == 0;
    int copy = argc == 11 && strcmp(argv[1], "copy") == 0;
    int reserve = argc == 11 && strcmp(argv[1], "reserve-copy") == 0;
    int probe = argc == 11 && strcmp(argv[1], "probe-reservation") == 0;
    int cancel = argc == 12 && strcmp(argv[1], "cancel-copy") == 0;
    int fill = argc == 12 && strcmp(argv[1], "fill-copy") == 0;
    int remove = argc == 16 && strcmp(argv[1], "remove-copy") == 0;
    int retire = argc == 16 && strcmp(argv[1], "retire-copy") == 0;
    int finish = argc == 16 && strcmp(argv[1], "finish-retirement") == 0;
    int clean = argc == 3 && strcmp(argv[1], "recovery-clean") == 0 && exact_hex(argv[2], 32);
    int transfer = cancel || rename || copy || reserve || probe || fill || remove || retire || finish;
    if (!prepare && !clean && !stamp && !transfer) return report("AQ1 ERROR UNSAFE");
    int from = prepare || clean ? -1 : location(argv[2], argv[3]);
    int to = transfer ? location(argv[4], argv[5]) : -1;
    if (!prepare && !clean && (from < 0 || (transfer && (to < 0 || from == to)))) return report("AQ1 ERROR UNSAFE");

    int root = open_storage();
    if (root < 0) return report("AQ1 ERROR UNSAFE");
    int dirs[2];
    dirs[0] = openat(root, "Download", DIR_FLAGS);
    struct stat downloads, quarantine;
    if (dirs[0] < 0 || fstat(dirs[0], &downloads) != 0) return report("AQ1 ERROR UNSAFE");
    if (prepare) {
        int current = open_storage();
        struct stat original_root, current_root;
        if (current < 0 || fstat(root, &original_root) != 0 || fstat(current, &current_root) != 0 ||
            !same_inode(&original_root, &current_root) || !same_directory(root, "Download", dirs[0])) {
            return report("AQ1 ERROR UNSAFE");
        }
        close(current);
        if (downloads.st_dev != original_root.st_dev) return report("AQ1 ERROR UNSUPPORTED");
        if (mkdirat(root, ".androbolic-quarantine", 0700) != 0 && errno != EEXIST) {
            return report("AQ1 ERROR UNAVAILABLE");
        }
    }
    dirs[1] = openat(root, ".androbolic-quarantine", DIR_FLAGS);
    if (dirs[1] < 0 || fstat(dirs[1], &quarantine) != 0 ||
        same_inode(&downloads, &quarantine)) return report("AQ1 ERROR UNSAFE");
    if (downloads.st_dev != quarantine.st_dev) return report("AQ1 ERROR UNSUPPORTED");
    if (prepare) return report(roots_unchanged(dirs) ? "AQ1 PREPARED" : "AQ1 ERROR CHANGED");
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) return report("AQ1 ERROR FAILED");
    if (clean) return recovery_clean(dirs[1], argv[2]);
    if (cancel) return from == 0 && to == 1 ? cancel_copy(dirs, argv[3], argv[5], argv + 6, argv[11])
                                           : report("AQ1 ERROR UNSAFE");
    if (reserve || probe) return reserve_copy(dirs, from, argv[3], to, argv[5], argv + 6, probe);
    if (copy || fill) return copy_file(dirs, from, argv[3], to, argv[5], argv + 6, fill ? argv[11] : NULL);
    if (finish) return finish_retirement(dirs, from, argv[3], to, argv[5], argv + 6, argv + 11);
    if (remove || retire) return remove_copy(dirs, from, argv[3], to, argv[5], argv + 6, argv + 11, retire);
    return stamp ? print_stamp(dirs, from, argv[3]) : move_file(dirs, from, argv[3], to, argv[5]);
}
