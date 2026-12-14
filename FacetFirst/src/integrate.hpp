// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "clip.hpp"
#include "envelope.hpp"
#include "crew.hpp"
namespace facet::area {
struct Total {
  double r, g, b, a;
  void add(Color c, double f) {
    r += c.r * f;
    g += c.g * f;
    b += c.b * f;
    a += f;
  }
  void update(const Total &v) {
    r += v.r;
    g += v.g;
    b += v.b;
    a += v.a;
  }
};
// A directed edge contributes integral(x dy). Clip it to a row and then
// split it at integer columns. The two adjacent difference entries contain
// the signed linear area on each side of that column boundary.
inline void integrate(Total *d, uint64_t *bits, double first, double last, double height,
                      Color color, int width) {
  if (first > last)
    std::swap(first, last);
  first = std::clamp(first, 0., double(width));
  last = std::clamp(last, 0., double(width));
  auto deposit = [&](int i, double weight, double y) {
    d[i].add(color, y * (1. - weight));
    d[i + 1].add(color, y * weight);
  };
  int left = int(first), right = int(last);
  // Every deposit writes column i and i+1. Set a conservative
  // row mask including both end columns, even for zero-length runs.
  int begin = left >> 6, end = (right + 1) >> 6;
  uint64_t lower = ~uint64_t(0) << (left & 63);
  uint64_t upper = ~uint64_t(0) >> (63 - ((right + 1) & 63));
  if (begin == end)
    bits[begin] |= lower & upper;
  else {
    bits[begin] |= lower;
    bits[end] |= upper;
    for (int i = begin + 1; i < end; ++i)
      bits[i] = ~uint64_t(0);
  }
  if (left == right) {
    deposit(left, .5 * (first + last) - left, height);
  } else {
    double step = height / (last - first);
    double from = first - left, to = last - right;
    deposit(left, .5 * (1. + from), (1. - from) * step);
    for (int i = left + 1; i < right; ++i)
      deposit(i, .5, step);
    if (to > 0)
      deposit(right, .5 * to, to * step);
  }
}
struct Workspace {
  vector<Total> accum;
  int pitch;
  vector<uint64_t> mask;
  explicit Workspace(int width)
      : accum(size_t(width + 2) * Band), pitch((width + 65) / 64), mask(pitch * Band) {}
  uint64_t *row(int i) { return mask.data() + size_t(i) * pitch; }
};
inline void repeat(uint8_t *&out, size_t n, int channels) {
  if (!n)
    return;
  // Use only non-overlapping blocks as memcpy sources. Always
  // duplicate the already quantized pixel, never a float estimate.
  size_t bytes = n * channels;
  const auto *from = out - channels;
  for (size_t step = channels; bytes; step *= 2) {
    size_t count = min(step, bytes);
    std::memcpy(out, from, count);
    bytes -= count;
    out += count;
  }
}
inline void rows(Surface &s, int band, const vector<const Segment *> &edges, Workspace &work) {
  const auto &a = s.a;
  int first = band * Band, end = min(first + Band, a.h);
  std::fill(work.mask.begin(), work.mask.end(), uint64_t(0));
  auto row = [&](int index) { return work.accum.data() + size_t(index - first) * (a.w + 2); };
  for (auto e : edges) {
    XY p = e->from, q = e->to;
    double sign = -1.;
    if (p.y > q.y) {
      std::swap(p, q);
      sign = 1.;
    }
    const Color color = s.view.exact[e->owner].color;
    const int start = max(first, int(std::floor(p.y)));
    const int finish = min(end, int(std::ceil(q.y)));
    for (int line = start; line < finish; ++line) {
      double u = max(p.y, double(line)), v = min(q.y, line + 1.);
      if (v <= u)
        continue;
      auto point = [&](double y) { return p.x + (q.x - p.x) * ((y - p.y) / (q.y - p.y)); };
      integrate(row(line), work.row(line - first), point(u), point(v), sign * (v - u), color, a.w);
    }
  }
  for (int y = first; y < end; ++y) {
    auto *deltas = row(y);
    auto *bits = work.row(y - first);
    bits[0] |= 1;
    int done = 0;
    const int components = a.transparent ? 4 : 3;
    auto *current = s.rgb.data() + s.stride * y + 1;
    Total sum{};
    for (int word = 0; word < work.pitch; ++word) {
      for (uint64_t m = bits[word]; m; m &= m - 1) {
        const int x = word * 64 + __builtin_ctzll(m);
        const Total delta = deltas[x];
        deltas[x] = {};
        if (x >= a.w)
          continue;
        if (x && delta.r == 0 && delta.g == 0 && delta.b == 0 && delta.a == 0)
          continue;
        repeat(current, size_t(x - done), components);
        done = x + 1;
        sum.update(delta);
        ensure(sum.a >= -2.e-6 && sum.a <= 1.000002,
               "unstable area coverage; try sample-grid mode");
        Total c = sum;
        c.a = std::clamp(c.a, 0., 1.);
        if (!a.transparent)
          c.add(a.paper, 1. - c.a);
        if (c.a > 1.e-12) {
          auto put = [&](double v) {
            int idx = int(std::clamp(v / c.a + .5, 0., 65535.));
            *current++ = s.gamma[size_t(idx)];
          };
          put(c.r);
          put(c.g);
          put(c.b);
        } else
          current += 3;
        if (a.transparent)
          *current++ = uint8_t(c.a * 255 + .5);
      }
    }
    repeat(current, size_t(a.w - done), components);
  }
}
inline size_t render(Surface &surface, Crew &team) {
  Tree tree(surface.view);
  const auto &settings = surface.a;
  constexpr int stride = 16;
  int count = int(tree.faces.size()), groups = (count + stride - 1) / stride;
  vector<vector<Segment>> fragments(groups);
  std::atomic<size_t> total{0};
  team.run(
      settings.threads, groups, [&]() { return Visibility(tree); },
      [&](int part, Visibility &solver) {
        solver.work = 0;
        auto &list = fragments[part];
        for (int i = part * stride; i < min(count, (part + 1) * stride); ++i) {
          solver.draw(i, list);
          ensure(list.size() < 524288, "too many fragments in one block");
        }
        ensure(total.fetch_add(list.size()) + list.size() <= 6000000,
               "fragment allocation limit; try sample-grid mode");
      });
  // Record geometry order here. It makes floating-point combinations repeatable
  // even with different task completion orders or different thread counts.
  vector<vector<const Segment *>> index((settings.h + Band - 1) / Band);
  size_t links = 0;
  for (const auto &block : fragments) {
    for (const Segment &edge : block) {
      int lo = max(0, int(std::floor(min(edge.from.y, edge.to.y))));
      int hi = min(settings.h, int(std::ceil(max(edge.from.y, edge.to.y))));
      if (hi <= lo)
        continue;
      const int start = lo / Band, finish = (hi - 1) / Band;
      links += size_t(finish - start + 1);
      ensure(links <= (1u << 24), "coverage index limit; try sample-grid mode");
      for (int i = start; i <= finish; ++i)
        index[i].push_back(&edge);
    }
  }
  ensure(links > 0, "nothing visible");
  team.run(
      settings.threads, int(index.size()), [&]() { return Workspace(settings.w); },
      [&](int item, Workspace &scratch) { rows(surface, item, index[item], scratch); });
  return links;
}
} // namespace facet::area
