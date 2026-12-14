// SPDX-License-Identifier: GPL-3.0-or-later
// Full 8-bit RGBA comparisons, on CPU, without resampling.
// A column slab carries the previous row's luma and residual. Border edges
// between adjacent slabs are evaluated by the slab on the right.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <algorithm>
#include <cmath>
#include <atomic>
#include <cstdint>

namespace {
constexpr int Block = 128, C = 13;
using U = std::int64_t;
using Byte = unsigned char;
struct alignas(64) Partial {
  U hist[3][256]{};
  U v[C]{};
  Partial() { v[5] = v[6] = v[10] = INT32_MAX; }
  void maximum(int magnitude, int offset) noexcept {
    if (magnitude > v[9] || (magnitude == v[9] && offset < v[10])) {
      v[9] = magnitude;
      v[10] = offset;
    }
  }
  void merge(const Partial &other) noexcept {
    for (int i = 0; i < 3; ++i)
      for (int j = 0; j < 256; ++j)
        hist[i][j] += other.hist[i][j];
    for (int j : {0, 1, 3, 4, 11, 12})
      v[j] += other.v[j];
    for (int j : {2, 7, 8})
      v[j] = std::max(v[j], other.v[j]);
    for (int j : {5, 6})
      v[j] = std::min(v[j], other.v[j]);
    maximum(int(other.v[9]), int(other.v[10]));
  }
};
inline float luma(const Byte *p) noexcept { return .2126f * p[0] + .7152f * p[1] + .0722f * p[2]; }
struct Residual {
  float y;
  int r, g, b;
  Residual() = default;
  Residual(const Byte *a, const Byte *b) noexcept
      : y(luma(b)), r(a[0] - b[0]), g(a[1] - b[1]), b(a[2] - b[2]) {}
  inline void edge(const Residual &neighbor, Partial &data) const noexcept {
    if (std::abs(y - neighbor.y) > 10.f) {
      int x0 = r - neighbor.r, x1 = g - neighbor.g, x2 = b - neighbor.b;
      data.v[11] += x0 * x0 + x1 * x1 + x2 * x2;
      data.v[12] += 3;
    }
  }
};
inline double reduce(const double *a) noexcept {
  return ((a[0] + a[1]) + (a[2] + a[3])) + ((a[4] + a[5]) + (a[6] + a[7]));
}
inline double product(const double *a, const double *b) noexcept {
  double d[8];
  for (int i = 0; i < 8; i++)
    d[i] = a[i] * b[i];
  return reduce(d);
}
inline void window(const double *a, const double *b, double &score, double &low) noexcept {
  double sa = 0., sb = 0., aa = 0., ab = 0., bb = 0.;
  for (int i = 0; i < 8; i++) {
    sa += reduce(a);
    sb += reduce(b);
    aa += product(a, a);
    ab += product(a, b);
    bb += product(b, b);
    if (i < 7) {
      a += Block;
      b += Block;
    }
  }
  double u = sa / 64., v = sb / 64., pu = u * u, pv = v * v, pp = u * v;
  double variance = aa / 64. - pu + bb / 64. - pv;
  score = (2. * pp + 6.5025) * (2. * (ab / 64. - pp) + 58.5225) /
          ((pu + pv + 6.5025) * (variance + 58.5225));
  low = (u - v) * (u - v);
}
struct Work {
  const Byte *a, *b;
  int w, h, tasks;
  double *similarity, *lf;
  std::atomic<int> column{0}, slot{0};
  Partial output[16];
  Work(const Byte *x, const Byte *y, int width, int height, double *z, double *l)
      : a(x), b(y), w(width), h(height), tasks((width + Block - 1) / Block), similarity(z), lf(l) {}
  void calculate(Partial &partial, int x0) const noexcept {
    const int n = std::min(w - x0, Block);
    Residual previous[Block];
    double first[8 * Block], second[8 * Block];
    auto *v = partial.v;
    for (int y = 0; y < h; ++y) {
      Residual left;
      int i = y * w + x0;
      if (x0)
        left = Residual(a + 4 * (i - 1), b + 4 * (i - 1));
      for (int j = 0; j < n; ++j, ++i) {
        const auto *r = a + 4 * i;
        const auto *s = b + 4 * i;
        const Residual d(r, s);
        int x = x0 + j, t = (y & 7) * Block + j;
        first[t] = luma(r);
        second[t] = d.y;
        if (x)
          d.edge(left, partial);
        if (y)
          d.edge(previous[j], partial);
        previous[j] = left = d;
        int p = std::abs(d.r), q = std::abs(d.g), z = std::abs(d.b), alpha = std::abs(r[3] - s[3]);
        partial.hist[0][p]++;
        partial.hist[1][q]++;
        partial.hist[2][z]++;
        int change = std::max({p, q, z});
        v[0] += alpha * alpha;
        v[1] += alpha != 0;
        v[2] = std::max(v[2], U(alpha));
        v[3] += !(change | alpha);
        if (change > 8) {
          ++v[4];
          v[5] = std::min(v[5], U(x));
          v[6] = std::min(v[6], U(y));
          v[7] = std::max(v[7], U(x));
          v[8] = std::max(v[8], U(y));
        }
        if (change >= v[9])
          partial.maximum(change, 3 * i + (change == p ? 0 : change == q ? 1 : 2));
      }
      if ((y & 7) == 7)
        for (int x = 0; x + 7 < n; x += 8) {
          int id = (y / 8) * (w / 8) + (x0 + x) / 8;
          window(first + x, second + x, similarity[id], lf[id]);
        }
    }
  }
  void run() noexcept {
    int q = slot.fetch_add(1, std::memory_order_relaxed);
    for (;;) {
      int col = column.fetch_add(1, std::memory_order_relaxed);
      if (col >= tasks)
        return;
      calculate(output[q], col * Block);
    }
  }
  static void CALLBACK thread(PTP_CALLBACK_INSTANCE, void *self, PTP_WORK) {
    static_cast<Work *>(self)->run();
  }
};
} // namespace
extern "C" __declspec(dllexport) int measure8(const Byte *x, const Byte *y, int width, int height,
                                              int workers, U *bins, U *stats, double *scores,
                                              double *low, int windows) noexcept {
  if (!x || !y || !bins || !stats || !scores || !low || width < 16 || height < 8 || width > 65536 ||
      height > 65536 || U(width) * height > 33554432 || workers < 1 || workers > 16 ||
      windows != (width / 8) * (height / 8))
    return 1;
  Work job(x, y, width, height, scores, low);
  workers = std::min(workers, job.tasks);
  auto pool = workers > 1 ? CreateThreadpoolWork(&Work::thread, &job, nullptr) : nullptr;
  if (pool)
    for (int i = 1; i < workers; ++i)
      SubmitThreadpoolWork(pool);
  job.run();
  if (pool) {
    WaitForThreadpoolWorkCallbacks(pool, FALSE);
    CloseThreadpoolWork(pool);
  }
  Partial all;
  for (auto &z : job.output)
    all.merge(z);
  for (int j = 0; j < 256; ++j)
    bins[j] = all.hist[0][j] + all.hist[1][j] + all.hist[2][j];
  std::copy(all.v, all.v + C, stats);
  return 0;
}
