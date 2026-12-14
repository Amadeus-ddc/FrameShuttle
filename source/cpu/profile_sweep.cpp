// SPDX-License-Identifier: GPL-3.0-or-later
// Build indexed cross-section surfaces in memory. No dependency on Blender or GPU.
// Each path transports its own frame. Rows have disjoint vertex, corner and UV ranges.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <atomic>
#include <cstdint>
#include <algorithm>
#include <cmath>
#include <memory>
#include <vector>
#include <limits>

namespace {
struct Vec {
  double x, y, z;
  Vec operator+(Vec b) const { return {x + b.x, y + b.y, z + b.z}; }
  Vec operator-(Vec b) const { return {x - b.x, y - b.y, z - b.z}; }
  Vec operator*(double f) const { return {x * f, y * f, z * f}; }
};
double dot(Vec a, Vec b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
Vec cross(Vec a, Vec b) {
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
Vec unit(Vec v) {
  double norm = std::sqrt(dot(v, v));
  if (!std::isfinite(norm) || norm <= 1e-12)
    throw 1;
  return v * (1. / norm);
}
Vec xyz(const double *p) { return {p[0], p[1], p[2]}; }
Vec advance(Vec before, Vec after, Vec side) {
  // q = shortest rotation taking before into after.
  Vec v = cross(before, after);
  double a = 1. + dot(before, after);
  double length = std::sqrt(a * a + dot(v, v));
  if (!(length > 1e-12))
    throw 1;
  a /= length;
  v = v * (1. / length);
  Vec w = cross(v, side) * 2.;
  Vec moved = side + w * a + cross(v, w);
  return unit(moved - after * dot(after, moved));
}
struct Row {
  Vec tangent, u, v;
  double d;
};
template <class Task> struct Team {
  Task &task;
  int count, grain;
  std::atomic<int> next{0};
  std::atomic<int> error{0};
  void work() noexcept {
    try {
      while (!error.load(std::memory_order_relaxed)) {
        int start = next.fetch_add(grain, std::memory_order_relaxed);
        if (start >= count)
          return;
        int last = std::min(count, start + grain);
        for (int i = start; i < last; ++i)
          task(i);
      }
    } catch (...) {
      error.store(1);
    }
  }
  static void CALLBACK worker(PTP_CALLBACK_INSTANCE, void *obj, PTP_WORK) {
    static_cast<Team *>(obj)->work();
  }
};
template <class Task> void parallel(int n, int threads, Task body) {
  Team<Task> group{body, n, std::max(1, n / (threads * 3))};
  PTP_WORK jobs = nullptr;
  if (threads > 1 && n > 1)
    jobs = CreateThreadpoolWork(&Team<Task>::worker, &group, nullptr);
  if (jobs) {
    for (int t = 1; t < std::min(n, threads); ++t)
      SubmitThreadpoolWork(jobs);
  }
  group.work();
  if (jobs) {
    WaitForThreadpoolWorkCallbacks(jobs, FALSE);
    CloseThreadpoolWork(jobs);
  }
  if (group.error.load())
    throw 1;
}
} // namespace
// The caller allocates packed C-order float32/int32 meshes and bool flags.
extern "C" __declspec(dllexport) int
profile_sweep(int k, int n, int m, int options, int workers, const double *points,
              const double *shape, const double *radius, const double *tilt, const double *up,
              const double *texcoords, const double *endcoords, float *verts, int *corners,
              int *offsets, float *uv, unsigned char *smooth, int nverts, int nloops,
              int nfaces) noexcept {
  try {
    const bool closed = options & 1, caps = options & 2, smooth_side = options & 4;
    if (k <= 0 || n < (closed ? 3 : 2) || m < 3 || (closed && caps) || options < 0 || options > 7 ||
        workers < 1 || workers > 16 || !points || !shape || !radius || !tilt || !verts ||
        !corners || !offsets || !smooth || (uv && (!texcoords || (caps && !endcoords))))
      return 1;
    const int spans = closed ? n : n - 1;
    if (int64_t(k) * n > INT32_MAX / m || int64_t(k) * n * m != nverts)
      return 2;
    const int64_t side_count = int64_t(k) * spans * m;
    if (4 * side_count + (caps ? 2LL * k * m : 0) != nloops ||
        side_count + (caps ? 2 * k : 0) != nfaces)
      return 2;
    // All scalar strides use size_t when multiplying the packed array length.
    std::unique_ptr<Row[]> rows(new Row[size_t(k) * n]);
    if (nverts < 12000)
      workers = 1;
    parallel(k, workers, [&](int path) {
      int i0 = path * n;
      Row *r = rows.get() + i0;
      auto point = [&](int j) { return xyz(points + size_t(i0 + j) * 3); };
      double total = 0.;
      for (int j = 0; j < spans; j++) {
        Vec step = point((j + 1 == n) ? 0 : j + 1) - point(j);
        double length = std::sqrt(dot(step, step));
        if (!(length > 1e-12) || !std::isfinite(length))
          throw 1;
        r[j].tangent = {step.x / length, step.y / length, step.z / length};
        r[j].d = total;
        total += length;
      }
      if (!(total > 0.) || !std::isfinite(total))
        throw 1;
      Vec previous = r[spans - 1].tangent;
      if (!closed) {
        r[n - 1].d = total;
        r[n - 1].tangent = previous;
      }
      for (int j = closed ? 0 : 1; j < spans; j++) {
        Vec next = r[j].tangent;
        if (j == 1 && !closed)
          previous = r[0].tangent;
        r[j].tangent = unit(previous + next);
        previous = next;
      }
      Vec t = r[0].tangent;
      Vec hint;
      if (up)
        hint = xyz(up + 3LL * path);
      else {
        double x = std::abs(t.x), y = std::abs(t.y), z = std::abs(t.z);
        hint = (x <= y && x <= z) ? Vec{1, 0, 0} : (y <= z ? Vec{0, 1, 0} : Vec{0, 0, 1});
      }
      Vec first = unit(hint - t * dot(hint, t));
      r[0].u = first;
      for (int j = 1; j < n; j++)
        r[j].u = advance(r[j - 1].tangent, r[j].tangent, r[j - 1].u);
      double roll = 0.;
      if (closed) {
        Vec end = advance(r[n - 1].tangent, t, r[n - 1].u);
        roll = std::atan2(dot(t, cross(end, first)), dot(end, first));
      }
      for (int j = 0; j < n; j++) {
        Row &a = r[j];
        a.d /= total;
        double spin = tilt[i0 + j] + roll * a.d;
        Vec u = unit(a.u * std::cos(spin) + cross(a.tangent, a.u) * std::sin(spin));
        a.u = u * radius[i0 + j];
        a.v = cross(a.tangent, u) * radius[i0 + j];
      }
    });
    const double bound = std::numeric_limits<float>::max();
    parallel(k * n, workers, [&](int q) {
      int path = q / n, j = q - path * n;
      Row &r = rows[q];
      Vec c = xyz(points + 3LL * q);
      const int base = q * m;
      float *ptr = verts + 3LL * base;
      for (int a = 0; a < m; a++) {
        Vec v = c + r.u * shape[2LL * a] + r.v * shape[2LL * a + 1];
        if (!(std::abs(v.x) <= bound && std::abs(v.y) <= bound && std::abs(v.z) <= bound))
          throw 1;
        ptr[0] = float(v.x);
        ptr[1] = float(v.y);
        ptr[2] = float(v.z);
        ptr += 3;
      }
      if (j < spans) {
        const int next = j + 1 == n ? path * n * m : base + m;
        const int f = (path * spans + j) * m;
        float v0 = float(r.d), v1 = j + 1 == n ? 1.f : float(rows[q + 1].d);
        for (int a = 0; a < m; a++) {
          int at = f + a, b = (a + 1 == m ? 0 : a + 1), idx = at * 4;
          offsets[at] = idx;
          smooth[at] = static_cast<unsigned char>(smooth_side);
          corners[idx] = base + a;
          corners[idx + 1] = base + b;
          corners[idx + 2] = next + b;
          corners[idx + 3] = next + a;
          if (uv) {
            float *tex = uv + 2LL * idx;
            float u0 = float(texcoords[a]), u1 = float(texcoords[a + 1]);
            tex[0] = u0;
            tex[1] = v0;
            tex[2] = u1;
            tex[3] = v0;
            tex[4] = u1;
            tex[5] = v1;
            tex[6] = u0;
            tex[7] = v1;
          }
        }
      }
      if (caps && (j == 0 || j == n - 1)) {
        int which = path * 2 + (j ? 1 : 0);
        int first = int(side_count * 4) + which * m;
        offsets[side_count + which] = first;
        smooth[side_count + which] = 0;
        for (int a = 0; a < m; a++) {
          int index = j ? a : m - 1 - a;
          corners[first + a] = base + index;
          if (uv) {
            uv[2LL * (first + a)] =
                j ? float(endcoords[2LL * index]) : 1.f - float(endcoords[2LL * index]);
            uv[2LL * (first + a) + 1] = float(endcoords[2LL * index + 1]);
          }
        }
      }
    });
    offsets[nfaces] = nloops;
    return 0;
  } catch (...) {
    return 3;
  }
}
