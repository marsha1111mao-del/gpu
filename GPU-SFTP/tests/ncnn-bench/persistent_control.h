// SPDX-License-Identifier: BSD-3-Clause
#ifndef GPU_PERSISTENT_CONTROL_H
#define GPU_PERSISTENT_CONTROL_H

#include <cerrno>
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

// A parent passes a bidirectional SOCK_SEQPACKET fd across exec. Each trial
// creates one process; READY gates formal inference, DONE gates destruction.
// Model/driver/BO lifetime therefore never depends on a time-slice boundary.
class PersistentControl {
public:
    bool initialize()
    {
        const char *value = std::getenv("GPU_NATIVE_CONTROL_FD");
        if (!value)
            return true;
        char *end = nullptr;
        errno = 0;
        const long parsed = std::strtol(value, &end, 10);
        if (errno || !value[0] || *end || parsed < 3 || parsed > INT_MAX)
            return false;
        int type = 0;
        socklen_t size = sizeof(type);
        if (getsockopt(int(parsed), SOL_SOCKET, SO_TYPE, &type, &size) ||
            type != SOCK_SEQPACKET)
            return false;
        fd = int(parsed);
        return true;
    }

    bool ready(unsigned int warmup, unsigned int iterations)
    {
        if (fd < 0)
            return true;
        char frame[128];
        const int size = std::snprintf(frame, sizeof(frame),
            "READY pid=%ld warmup=%u iterations=%u\n", long(getpid()), warmup, iterations);
        return send_frame(frame, size) && receive("START\n");
    }

    bool notify_complete()
    {
        return fd < 0 || send_frame("DONE status=0\n", 14);
    }

    bool cleanup()
    {
        return fd < 0 || receive("CLEANUP\n");
    }

private:
    int fd = -1;

    bool send_frame(const char *frame, size_t length)
    {
        ssize_t sent;
        do { sent = send(fd, frame, length, MSG_NOSIGNAL); } while (sent < 0 && errno == EINTR);
        return sent == ssize_t(length);
    }

    bool receive(const char *expected)
    {
        struct pollfd input = {fd, POLLIN, 0};
        int result;
        do { result = poll(&input, 1, 600000); } while (result < 0 && errno == EINTR);
        if (result <= 0 || !(input.revents & POLLIN))
            return false;
        char frame[128];
        struct iovec iov = {frame, sizeof(frame)};
        struct msghdr message = {};
        message.msg_iov = &iov;
        message.msg_iovlen = 1;
        ssize_t received;
        do { received = recvmsg(fd, &message, 0); } while (received < 0 && errno == EINTR);
        return received == ssize_t(std::strlen(expected)) &&
            !(message.msg_flags & MSG_TRUNC) &&
            !std::memcmp(frame, expected, size_t(received));
    }
};
#endif
