// 只使用临时目录中经锁定补丁处理的真实会话管理器和 WebSocket 读写实现。
#include "session.h"
#include "omni.h"
#include "httplib.h"

#include <cassert>
#include <chrono>
#include <future>
#include <vector>

using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;

// 先发关闭确认，延后回收。正常、错误代次、重复请求和并发重连必须各守边界。
static void handoff(bool http) {
    omni_context context;
    SessionManager manager;
    const auto first = manager.allocate();
    assert(!first.empty() && manager.allocate().empty());
    assert(manager.activate(first, &context, false));
    std::promise<void> notice, allow_close;
    manager.set_close_callback(first, [&] {
        assert(manager.has_active() && context.break_event.load());
        notice.set_value();
        allow_close.get_future().wait();
    });
    assert(!manager.request_transport_close("wrong") && !context.break_event.load());
    assert(manager.allocate().empty());
    auto ending = std::async(std::launch::async, [&] {
        assert(manager.request_transport_close(first, http));
        if (!http) {
            notice.set_value();
            allow_close.get_future().wait();
        }
        manager.close(first);
    });
    notice.get_future().wait();
    assert(!manager.request_transport_close(first) && context.break_event.load() == http);
    std::vector<std::future<std::string>> contenders;
    for (int i = 0; i < 8; ++i) {
        contenders.emplace_back(std::async(std::launch::async, [&] { return manager.allocate(); }));
    }
    manager.close("wrong");
    for (auto & attempt : contenders) assert(attempt.wait_for(2ms) == std::future_status::timeout);
    allow_close.set_value();
    ending.get();
    std::string winner;
    for (auto & attempt : contenders) {
        auto next = attempt.get();
        if (!next.empty()) {
            assert(winner.empty());
            winner = next;
        }
    }
    assert(!winner.empty() && winner != first && manager.activate(winner, &context, false));
    manager.close(first);
    assert(manager.get(winner) && manager.has_active());
    assert(manager.request_transport_close(winner, false));
    auto waiting = std::async(std::launch::async, [&] { return manager.allocate(); });
    assert(waiting.wait_for(10ms) == std::future_status::timeout);
    manager.shutdown();
    assert(waiting.wait_for(1s) == std::future_status::ready && waiting.get().empty());
}

// 实际等待生产上限后仍无权释放上一代。真正释放后才可重新分配。
static void bounded_wait() {
    SessionManager manager;
    const auto first = manager.allocate();
    assert(manager.activate(first, nullptr, false));
    assert(manager.request_transport_close(first, false));
    const auto start = Clock::now();
    assert(manager.allocate().empty());
    assert(Clock::now() - start >= 7s);
    assert(manager.has_active() && manager.get(first));
    manager.close(first);
    assert(!manager.allocate().empty());
}

namespace httplib::ws {
// 在帧头或掩码前停下首个读线程。另一个线程只能发关闭帧，不应抢读或改写超时。
struct MemoryStream final : Stream {
    std::string bytes;
    std::promise<void> entered, release;
    std::atomic<bool> waiting{false};
    std::atomic<int> writes{0}, timeouts{0};
    bool pause = false;

    // 按 WS 客户端格式生成短掩码帧，测试中不创建套接字。
    static std::string frame(unsigned char opcode, std::string data) {
        const std::string mask = "mask";
        std::string out{static_cast<char>(0x80 | opcode), static_cast<char>(0x80 | data.size())};
        for (size_t i = 0; i < data.size(); ++i) data[i] ^= mask[i % 4];
        return out + mask + data;
    }

    // 进入模拟阻塞前通知测试线程，握手路径不能在这里等待自身的响应。
    ssize_t read(char * buffer, size_t length) override {
        assert(!waiting.load() && length <= bytes.size());
        if (pause && length == 4) {
            pause = false;
            waiting.store(true);
            entered.set_value();
            assert(release.get_future().wait_for(2s) == std::future_status::ready);
            waiting.store(false);
        }
        bytes.copy(buffer, length);
        bytes.erase(0, length);
        return static_cast<ssize_t>(length);
    }

    // 真实关闭路径会写帧，串行时仍须等待对端确认。
    ssize_t write(const char *, size_t length) override {
        ++writes;
        return static_cast<ssize_t>(length);
    }
    // 禁止关闭线程修改正在进行的读操作。
    void set_read_timeout(time_t, time_t) override {
        assert(!waiting.load());
        ++timeouts;
    }
    // 内存流始终有预置输入。
    bool is_readable() const override { return true; }
    // 控制阻塞点由 read 的同步信号负责。
    bool wait_readable() const override { return true; }
    // 写入只计数，无需等待套接字。
    bool wait_writable() const override { return true; }
    // 内存测试不产生远端地址。
    void get_remote_ip_and_port(std::string &, int &) const override {}
    // 内存测试不产生本机地址。
    void get_local_ip_and_port(std::string &, int &) const override {}
    // 不允许底层库误用真实文件描述符。
    socket_t socket() const override { return INVALID_SOCKET; }
    // 合成流无需记录网络时长。
    time_t duration() const override { return 0; }
};

struct ReuseProbe {
    // 同一关闭帧和半读文本帧都保持单一读者，晚到文本由业务层按会话失效。
    static void overlap(bool text) {
        MemoryStream stream;
        stream.bytes = MemoryStream::frame(text ? 1 : 8, text ? "example" : "\x03\xe8");
        stream.pause = true;
        Request request;
        WebSocket ws(stream, request, true, 0, 0);
        std::string message;
        auto reading = std::async(std::launch::async, [&] { return ws.read(message); });
        stream.entered.get_future().wait();
        ws.close(CloseStatus::Normal, "client_closed");
        stream.release.set_value();
        assert(reading.get() == (text ? ReadResult::Text : ReadResult::Fail));
        assert(!text || message == "example");
        assert(stream.writes > 0 && stream.timeouts == 0 && stream.bytes.empty());
    }
    // 无其他读线程时继续原有握手。非法 UTF-8 会在 read 内重入 close，不可死锁。
    static void serial(bool invalid) {
        MemoryStream stream;
        stream.bytes = MemoryStream::frame(8, "\x03\xe8");
        if (invalid) stream.bytes.insert(0, MemoryStream::frame(1, "\xff"));
        Request request;
        WebSocket ws(stream, request, true, 0, 0);
        std::string message;
        if (invalid) assert(ws.read(message) == ReadResult::Fail);
        else ws.close();
        int sent = stream.writes.load();
        ws.close();
        assert(sent > 0 && stream.writes == sent && stream.timeouts == 1 && stream.bytes.empty());
    }
};
}

// 场景由 pytest 独立调用，使用进程级超时检测互等。
int main(int argc, char ** argv) {
    assert(argc == 2);
    const std::string task = argv[1];
    if (task == "timeout") bounded_wait();
    else if (task == "handoff") {
        handoff(true);
        handoff(false);
    } else {
        assert(task == "transport");
        for (bool value : {true, false}) {
            httplib::ws::ReuseProbe::overlap(value);
            httplib::ws::ReuseProbe::serial(value);
        }
    }
}
