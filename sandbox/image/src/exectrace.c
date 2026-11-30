/* Loaded into every dynamically linked program of the sandbox (through /etc/ld.so.preload): when a program
 * starts, it says so on a local datagram socket: pid, parent, user, working directory, command line.
 * sandbox-exectrace writes that down. It never waits, never fails loudly, and changes nothing for the program:
 * no receiver, no room in the queue, anything unexpected -> the program just goes on. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define SOCKET_PATH "/run/sandbox/exec.sock"

__attribute__((constructor)) static void sandbox_exectrace(void)
{
    int saved = errno;
    char buf[6144];
    struct sockaddr_un addr;
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0)
        goto out;
    memset(&addr, 0, sizeof addr);
    addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, SOCKET_PATH, sizeof SOCKET_PATH);
    int n = snprintf(buf, 64, "%d %d %d\n", (int)getpid(), (int)getppid(), (int)getuid());
    ssize_t r = readlink("/proc/self/cwd", buf + n, 1024);
    if (r > 0)
        n += (int)r;
    buf[n++] = '\n';
    int c = open("/proc/self/cmdline", O_RDONLY | O_CLOEXEC);
    if (c >= 0) {
        r = read(c, buf + n, sizeof buf - (size_t)n);
        if (r > 0)
            n += (int)r;
        close(c);
    }
    sendto(fd, buf, (size_t)n, MSG_DONTWAIT | MSG_NOSIGNAL, (struct sockaddr *)&addr, sizeof addr);
    close(fd);
out:
    errno = saved;
}
