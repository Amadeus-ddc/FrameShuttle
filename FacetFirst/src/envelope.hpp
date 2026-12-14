// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "lens.hpp"
namespace facet {
// A half-open run of covered samples and its owner. Along a horizontal
// line, an orthographic triangle has affine depth. Two such expressions
// can change order at most once over any overlapping interval.
struct Piece {
  int l, r, id;
};
struct Resolver {
  const vector<Tri> &all;
  vector<Piece> lines, front, temp;
  int y = 0;
  explicit Resolver(const View &v) : all(v.triangles) {}
  inline void add(int l, int r, int id) {
    if (l >= r)
      return;
    if (!temp.empty() && temp.back().id == id && temp.back().r == l)
      temp.back().r = r;
    else
      temp.push_back({l, r, id});
  }
  inline void overlap(int lo, int hi, int a, int b) {
    const auto &u = all[a];
    const auto &v = all[b];
    const double m = v.dx - u.dx;
    const double k = (v.z0 - u.z0) + (v.dy - u.dy) * y;
    // a belongs to the left input half, resolving ties in original face order.
    const bool from_b = k + m * lo > 0.;
    const int first = from_b ? b : a;
    if (hi - lo <= 1 || (k + m * (hi - 1) > 0.) == from_b) {
      add(lo, hi, first);
      return;
    }
    int i = lo + 1, j = hi - 1;
    while (i < j) {
      int mid = i + (j - i) / 2;
      if ((k + m * mid > 0.) == from_b)
        i = mid + 1;
      else
        j = mid;
    }
    add(lo, i, first);
    add(i, hi, from_b ? a : b);
  }
  void join(size_t start, size_t split) {
    const size_t end = front.size();
    if (front[split - 1].r <= front[split].l)
      return;
    temp.clear();
    size_t i = start, j = split;
    while (i < split && j < end) {
      Piece &a = front[i];
      Piece &b = front[j];
      if (a.r <= b.l) {
        add(a.l, a.r, a.id);
        ++i;
        continue;
      }
      if (b.r <= a.l) {
        add(b.l, b.r, b.id);
        ++j;
        continue;
      }
      const int l = max(a.l, b.l), r = min(a.r, b.r);
      if (a.l < l)
        add(a.l, l, a.id);
      else if (b.l < l)
        add(b.l, l, b.id);
      overlap(l, r, a.id, b.id);
      if (r == a.r)
        ++i;
      else
        a.l = r;
      if (r == b.r)
        ++j;
      else
        b.l = r;
    }
    while (i < split) {
      auto p = front[i++];
      add(p.l, p.r, p.id);
    }
    while (j < end) {
      auto p = front[j++];
      add(p.l, p.r, p.id);
    }
    front.resize(start);
    front.insert(front.end(), temp.begin(), temp.end());
  }
  void reduce(size_t first, size_t end) {
    if (end == first + 1) {
      front.push_back(lines[first]);
      return;
    }
    const size_t halfway = (first + end) / 2;
    const size_t start = front.size();
    reduce(first, halfway);
    const size_t split = front.size();
    reduce(halfway, end);
    join(start, split);
  }
  const vector<Piece> &visible(const vector<int> &bin, int row, int width) {
    y = row;
    lines.clear();
    front.clear();
    for (int i : bin) {
      const auto &p = all[i];
      if (row < p.y0 || row >= p.y1)
        continue;
      double first = p.side.at(row), last = (row < p.change ? p.first : p.last).at(row);
      if (last < first)
        std::swap(first, last);
      const int l = first_sample(first, width), r = first_sample(last, width);
      if (l < r)
        lines.push_back({l, r, i});
    }
    if (!lines.empty())
      reduce(0, lines.size());
    return front;
  }
};
struct Acc {
  int64_t r, g, b, a;
  inline void add(Color c, int count) {
    r += int64_t(c.r) * count;
    g += int64_t(c.g) * count;
    b += int64_t(c.b) * count;
    a += count;
  }
  inline void sum(Acc v) {
    r += v.r;
    g += v.g;
    b += v.b;
    a += v.a;
  }
};
using Table = std::array<uint8_t, 65536>;
inline Table transfer() {
  Table t{};
  size_t prev = 0;
  for (int v = 0; v < 255; ++v) {
    const double s = (v + .5) / 255.;
    const double value = s <= .04045 ? s / 12.92 : std::pow((s + .055) / 1.055, 2.4);
    const size_t next = size_t(std::ceil(value * 65535));
    ensure(next > prev && next < t.size(), "invalid sRGB threshold");
    std::fill(t.data() + prev, t.data() + next, uint8_t(v));
    prev = next;
  }
  std::fill(t.data() + prev, t.data() + t.size(), uint8_t(255));
  return t;
}
struct Surface {
  const View &view;
  const Settings &a;
  Table gamma = transfer();
  size_t stride;
  vector<uint8_t> rgb;
  Surface(const View &v, const Settings &settings)
      : view(v), a(settings), stride(1 + size_t(a.w) * (a.transparent ? 4 : 3)),
        rgb(stride * a.h, 0) {}
  bool band(int number, Resolver &resolve, vector<Acc> &diff) {
    bool covered = false;
    const int n = a.n, count = n * n;
    const auto &list = view.bins[number];
    auto boundary = [&](int x, Color c, int sign) {
      const int pos = x / n, rem = x - pos * n;
      diff[pos].add(c, (n - rem) * sign);
      if (rem)
        diff[pos + 1].add(c, rem * sign);
    };
    for (int line = Band * number; line < min(a.h, (number + 1) * Band); ++line) {
      std::fill(diff.begin(), diff.end(), Acc{});
      for (int sub = 0; sub < n && !list.empty(); ++sub) {
        const auto &visible = resolve.visible(list, line * n + sub, a.w * n);
        if (!visible.empty())
          covered = true;
        for (const auto &p : visible) {
          auto c = view.triangles[p.id].tint;
          boundary(p.l, c, 1);
          boundary(p.r, c, -1);
        }
      }
      auto *dest = rgb.data() + stride * line + 1;
      Acc value{};
      for (int x = 0; x < a.w; ++x) {
        const auto &change = diff[x];
        if (x && !(change.r | change.g | change.b | change.a)) {
          const int step = a.transparent ? 4 : 3;
          if (step == 4) {
            std::memcpy(dest, dest - 4, 4);
            dest += 4;
          } else {
            std::memcpy(dest, dest - 3, 3);
            dest += 3;
          }
          continue;
        }
        value.sum(change);
        ensure(value.a >= 0 && value.a <= count, "invalid depth coverage");
        Acc cur = value;
        if (!a.transparent)
          cur.add(a.paper, int(count - value.a));
        if (cur.a) {
          const auto emit = [&](int64_t v) {
            const int64_t i = (v + cur.a / 2) / cur.a;
            ensure(uint64_t(i) < 65536, "invalid color accumulation");
            return gamma[size_t(i)];
          };
          *dest++ = emit(cur.r);
          *dest++ = emit(cur.g);
          *dest++ = emit(cur.b);
        } else
          dest += 3;
        if (a.transparent)
          *dest++ = uint8_t((cur.a * 255 + count / 2) / count);
      }
    }
    return covered;
  }
  void draw() {
    std::atomic<int> next{0};
    std::atomic<bool> any{false}, stop{false};
    std::exception_ptr failure;
    std::mutex lock;
    auto raster = [&]() {
      try {
        Resolver resolve(view);
        vector<Acc> diff(size_t(a.w) + 2);
        while (!stop.load(std::memory_order_relaxed)) {
          int part = next.fetch_add(1, std::memory_order_relaxed);
          if (size_t(part) >= view.bins.size())
            break;
          if (band(part, resolve, diff))
            any.store(true, std::memory_order_relaxed);
        }
      } catch (...) {
        std::lock_guard<std::mutex> guard(lock);
        if (!failure)
          failure = std::current_exception();
        stop.store(true);
      }
    };
    vector<std::thread> workers;
    workers.reserve(size_t(a.threads));
    try {
      for (int i = 1; i < min(int(view.bins.size()), a.threads); ++i)
        workers.emplace_back(raster);
      raster();
    } catch (...) {
      stop.store(true);
      for (auto &t : workers)
        t.join();
      throw;
    }
    for (auto &t : workers)
      t.join();
    if (failure)
      std::rethrow_exception(failure);
    ensure(any.load(), "no samples covered; change orientation, resolution or sampling");
  }
};
} // namespace facet
