// SPDX-License-Identifier: GPL-3.0-only
// UDP front end for the Mahimahi link service loop. See rationalize.inc and COPYING.
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstring>
#include <endian.h>
#include <fstream>
#include <iostream>
#include <memory>
#include <netinet/in.h>
#include <poll.h>
#include <queue>
#include <random>
#include <stdexcept>
#include <vector>
using namespace std;

constexpr uint64_t MS = 1000000, SECOND = 1000 * MS;
constexpr unsigned PACKET_SIZE = 1500, RECEIVER = 24800;
uint64_t now_ns() {
    return chrono::duration_cast<chrono::nanoseconds>(chrono::steady_clock::now().time_since_epoch()).count();
}
sockaddr_in6 local(int port) {
    sockaddr_in6 addr{};
    addr.sin6_family = AF_INET6;
    addr.sin6_port = htons(port);
    addr.sin6_addr = in6addr_loopback;
    return addr;
}
int udp(int port) {
    int fd = socket(AF_INET6, SOCK_DGRAM | SOCK_NONBLOCK, 0);
    auto addr = local(port);
    int size = 4 << 20;
    if (fd < 0 || bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof addr)
        || setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size, sizeof size))
        throw runtime_error("UDP bind failed");
    return fd;
}
void send_udp(int fd, const string &s, const sockaddr_in6 &to) {
    if (sendto(fd, s.data(), s.size(), 0, reinterpret_cast<const sockaddr*>(&to), sizeof to)
        != static_cast<ssize_t>(s.size())) throw runtime_error("UDP send failed");
}
uint64_t field(const string &s, unsigned i) {
    uint64_t n;
    memcpy(&n, s.data() + i * 8, 8);
    return be64toh(n);
}
struct Packet {
    string contents;
    uint64_t arrival_time = 0;
    bool background = false;
};
struct Fifo {
    size_t bytes = 0;
    queue<Packet> packets;
    bool empty() const { return packets.empty(); }
    Packet dequeue() {
        auto p = move(packets.front());
        packets.pop();
        bytes -= p.contents.size();
        return p;
    }
};
struct LinkQueue {
    uint64_t delay, limit;
    bool data;
    vector<uint64_t> opportunities;
    size_t index = 0;
    Fifo fifo;
    Fifo *packet_queue_ = &fifo;
    Packet packet_in_transit_;
    unsigned packet_in_transit_bytes_left_ = 0;
    queue<pair<uint64_t,string>> pending;
    LinkQueue(string filename, uint64_t ms, uint64_t capacity, bool forward)
        : delay(ms * MS), limit(capacity), data(forward) {
        ifstream f(filename);
        uint64_t t;
        while (f >> t) opportunities.push_back(t * MS);
        if (!f.eof() || opportunities.empty() || !is_sorted(opportunities.begin(), opportunities.end()))
            throw runtime_error("invalid trace " + filename);
    }
    uint64_t next_delivery_time() const {
        return index < opportunities.size() ? opportunities[index] : UINT64_MAX;
    }
    void use_a_delivery_opportunity() { ++index; }
    void rationalize(uint64_t now);
    void record_departure(uint64_t t, Packet &p) {
        if (p.background) return;
        // Keep the original delay sample and its departure bucket on the trace clock.
        if (data) cout << "Q " << t - p.arrival_time << ' ' << t / SECOND << '\n';
        pending.emplace(t + delay, move(p.contents));
    }
    bool enqueue(uint64_t t, string &&s, bool background) {
        rationalize(t);
        if (fifo.bytes + s.size() > limit) return false;
        fifo.bytes += s.size();
        fifo.packets.push(Packet{move(s), t, background});
        return true;
    }
    uint64_t pump(uint64_t t, int fd, const sockaddr_in6 &dest) {
        rationalize(t);
        while (!pending.empty() && pending.front().first <= t) {
            // Independent lower bound for the receiver's arrival timestamp.
            if (data) cout << "A " << now_ns() << ' ' << field(pending.front().second, 4) << '\n';
            send_udp(fd, pending.front().second, dest);
            pending.pop();
        }
        uint64_t next = fifo.empty() && !packet_in_transit_bytes_left_ ? UINT64_MAX : next_delivery_time();
        return pending.empty() ? next : min(next, pending.front().first);
    }
};
#include "rationalize.inc"

struct Path {
    unsigned id;
    int fd;
    sockaddr_in6 sender{};
    LinkQueue up, down;
    mt19937 rng;
    double loss;
    bool supplement;
    uint64_t background = 0;
    Path(unsigned i, char **args, int seed, bool extra)
        : id(i), fd(udp(RECEIVER + 1 + id)),
          up(args[0], stoul(args[2]), stoul(args[3]), true),
          down(args[1], stoul(args[2]), stoul(args[3]), false),
          rng(seed + id * 7919), loss(stod(args[4])), supplement(extra) {}
    void receive(uint64_t t, unsigned bg_bytes, vector<vector<unsigned>> &traffic) {
        char buf[2048];
        sockaddr_in6 src{};
        socklen_t len = sizeof src;
        auto n = recvfrom(fd, buf, sizeof buf, 0, reinterpret_cast<sockaddr*>(&src), &len);
        if (n < 0) {
            if (errno == EAGAIN || errno == EINTR) return;
            throw runtime_error("recvfrom");
        }
        string s(buf, n);
        auto port = ntohs(src.sin6_port);
        if (bg_bytes && port >= 24900 && size_t(port - 24900) < traffic.size() && s.size() == bg_bytes) {
            ++traffic.at(port - 24900).at(t / SECOND);
            ++background;
            up.enqueue(t, move(s), true);
            return;
        }
        if (n < 96 || field(s, 0) != 0x4f54524855425531ULL || field(s, 1) != 1 || field(s, 5) != id)
            throw runtime_error("invalid packet");
        if (port == RECEIVER) {
            if (n != 96 || field(s, 2) != 2 || !sender.sin6_port) throw runtime_error("invalid ACK");
            down.enqueue(t, move(s), false);
            return;
        }
        if (n != PACKET_SIZE || field(s, 2) != 1 || (sender.sin6_port && sender.sin6_port != src.sin6_port))
            throw runtime_error("invalid data");
        sender = src;
        auto seq = field(s, 3), tx = field(s, 4);
        const bool lost = (supplement ? (tx % 50 == 0) : (rng() < loss * (1.0 + rng.max())))
                          || !up.enqueue(t, move(s), false);
        cout << "T " << t << ' ' << seq << ' ' << tx << ' ' << id << ' ' << lost << '\n';
    }
};

// duration, seed, supplementary loss test, background count/bytes/rate, then paths.
int main(int argc, char **argv) try {
    ios::sync_with_stdio(false);
    if (argc < 12 || (argc - 7) % 5) throw runtime_error("invalid path arguments");
    const uint64_t end = stoul(argv[1]) * SECOND;
    const unsigned flows = stoul(argv[4]), bytes = stoul(argv[5]);
    const uint64_t interval = flows ? bytes * 8000ULL / stoul(argv[6]) : 0;
    vector<unique_ptr<Path>> paths;
    vector<pollfd> fds;
    for (int i = 7; i < argc; i += 5) {
        paths.emplace_back(new Path(paths.size(), argv+i, stoi(argv[2]), stoi(argv[3])));
        fds.push_back({paths.back()->fd, POLLIN, 0});
    }
    vector<int> background;
    vector<vector<unsigned>> traffic(flows, vector<unsigned>(end / SECOND));
    for (unsigned i = 0; i < flows; ++i) background.push_back(udp(24900+i));
    const string payload(bytes, 'b');
    const auto sink = local(RECEIVER);
    const auto bottleneck = local(RECEIVER+1);
    cerr << "ready" << endl;
    if (poll(fds.data(), fds.size(), 5000) <= 0) throw runtime_error("no data within 5 s");
    const auto start = now_ns();
    cout << "S " << start << '\n';
    uint64_t next_bg = flows ? 0 : UINT64_MAX;
    while (true) {
        const auto t = now_ns() - start;
        if (t >= end) break;
        while (next_bg <= t) {
            for (auto fd : background) send_udp(fd, payload, bottleneck);
            next_bg += interval;
        }
        auto deadline = min(end, next_bg);
        for (auto &p : paths) {
            if (fds[p->id].revents & POLLIN) p->receive(t, bytes, traffic);
            deadline = min(deadline, p->up.pump(t, p->fd, sink));
            deadline = min(deadline, p->down.pump(t, p->fd, p->sender));
        }
        auto elapsed = now_ns() - start;
        auto ns = deadline > elapsed ? deadline - elapsed : 0;
        timespec wait{long(ns / SECOND), long(ns % SECOND)};
        if (ppoll(fds.data(), fds.size(), &wait, nullptr) < 0 && errno != EINTR)
            throw runtime_error("poll failed");
    }
    for (unsigned i = 0; i < flows; ++i) {
        cout << "F " << i;
        for (auto count : traffic[i]) cout << ' ' << count;
        cout << '\n';
    }
    cout << "B " << paths[0]->background << endl;
    if (!cout) throw runtime_error("link event stream write failed");
    cerr << "done" << endl;
    cin.get(); // keep UDP endpoints alive while the supervisor stops sender and receiver
    return 0;
} catch (const exception &e) {
    cerr << e.what() << endl;
    return 1;
}
