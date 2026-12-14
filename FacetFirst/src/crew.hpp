// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "lens.hpp"
#include <condition_variable>
#include <functional>
namespace facet::area {
// One render owns its workers until the PNG is encoded. No process-wide cache
// or asynchronous work survives the call. Exceptions are rethrown by the owner.
class Crew {
  std::mutex signal;
  std::condition_variable start, complete;
  std::vector<std::thread> lanes;
  const std::function<void()> *active = nullptr;
  unsigned generation = 0;
  int remaining = 0, participate = 0;
  bool closing = false;
  void agent(int id) {
    unsigned seen = 0;
    std::unique_lock<std::mutex> hold(signal);
    for (;;) {
      start.wait(hold, [&]() { return seen != generation || closing; });
      if (closing)
        return;
      seen = generation;
      if (id > participate)
        continue;
      const auto *task = active;
      hold.unlock();
      (*task)();
      hold.lock();
      if (!--remaining)
        complete.notify_one();
    }
  }

public:
  Crew() = default;
  Crew(const Crew &) = delete;
  Crew &operator=(const Crew &) = delete;
  ~Crew() {
    {
      std::lock_guard<std::mutex> hold(signal);
      closing = true;
    }
    start.notify_all();
    for (auto &lane : lanes)
      lane.join();
  }
  template <class Make, class Step>
  void run(int threads, int jobs, Make &&factory, Step &&element) {
    if (jobs <= 0)
      return;
    const int others = min(threads, jobs) - 1;
    if (!others) {
      auto scratch = factory();
      for (int i = 0; i < jobs; ++i)
        element(i, scratch);
      return;
    }
    std::atomic<int> next{0};
    std::atomic<bool> stop{false};
    std::exception_ptr why;
    const std::function<void()> work = [&]() {
      try {
        auto scratch = factory();
        while (!stop.load(std::memory_order_relaxed)) {
          int i = next.fetch_add(1, std::memory_order_relaxed);
          if (i >= jobs)
            break;
          element(i, scratch);
        }
      } catch (...) {
        std::lock_guard<std::mutex> hold(signal);
        if (!why)
          why = std::current_exception();
        stop.store(true);
      }
    };
    {
      std::lock_guard<std::mutex> hold(signal);
      // All workers are created before the first generation changes.
      // If a later phase needs more lanes, new ones cannot see old work.
      lanes.reserve(size_t(others));
      while (int(lanes.size()) < others) {
        const int id = int(lanes.size()) + 1;
        lanes.emplace_back([this, id]() { agent(id); });
      }
      remaining = participate = others;
      active = &work;
      ++generation;
    }
    start.notify_all();
    work();
    {
      std::unique_lock<std::mutex> hold(signal);
      complete.wait(hold, [&]() { return remaining == 0; });
      active = nullptr;
    }
    if (why)
      std::rethrow_exception(why);
  }
};
} // namespace facet::area
