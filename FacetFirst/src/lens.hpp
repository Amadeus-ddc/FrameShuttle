// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "basics.hpp"
namespace facet {
struct Basis {
  Point right, up, eye;
  explicit Basis(const Settings &a) {
    constexpr double unit = 3.1415926535897932384626433832795 / 180.;
    double az = a.azimuth * unit, el = a.elevation * unit;
    double ac = std::cos(az), as = std::sin(az), ec = std::cos(el), es = std::sin(el);
    right = {ac, as, 0};
    up = {-as * es, ac * es, ec};
    eye = {as * ec, -ac * ec, es};
  }
  Point camera(Point p) const { return {right.dot(p), up.dot(p), eye.dot(p)}; }
};
struct Bounds {
  Point low{1e300, 1e300, 1e300}, high{-1e300, -1e300, -1e300};
  void extend(Point p) {
    low = {min(low.x, p.x), min(low.y, p.y), min(low.z, p.z)};
    high = {max(high.x, p.x), max(high.y, p.y), max(high.z, p.z)};
  }
};
struct Edge {
  double origin, step;
  Edge() = default;
  Edge(Point a, Point b) {
    if (a.y == b.y) {
      origin = a.x;
      step = 0.;
    } else {
      step = (b.x - a.x) / (b.y - a.y);
      origin = a.x - a.y * step;
    }
  }
  double at(int y) const { return origin + y * step; }
};
struct Tri {
  Edge side, first, last;
  double dx, dy, z0;
  Color tint;
  int y0, change, y1;
};
constexpr int Band = 8;
struct Projected {
  Point a, b, c;
  double dx, dy, z0;
  Color color;
};
struct View {
  vector<Projected> exact;
  vector<Tri> triangles;
  vector<vector<int>> bins;
  int empty = 0, parallel = 0, thin = 0;
  size_t links = 0;
  Point center{};
  double scale = 0.;
};
inline Color tint(Point n, const Settings &options) {
  if (n.z < 0)
    n = n * (-1.);
  double diffuse = .5 + .5 * n.dot(options.direction);
  diffuse = std::clamp(diffuse, 0., 1.);
  return diffuse < .67 ? mix(options.dark, options.midtone, diffuse / .67)
                       : mix(options.midtone, options.light, (diffuse - .67) / .33);
}
inline int first_sample(double x, int limit) {
  ensure(std::isfinite(x), "invalid projected coordinate");
  if (x <= 0)
    return 0;
  if (x >= limit)
    return limit;
  return int(std::ceil(x));
}
inline View prepare(vector<Face> &model, const Settings &a, const uint8_t *faceColors = nullptr) {
  Basis basis(a);
  View view;
  view.bins.resize((a.h + Band - 1) / Band);
  auto &all = view.triangles;
  Bounds world;
  for (const auto &f : model) {
    world.extend(f.a);
    world.extend(f.b);
    world.extend(f.c);
  }
  Point p = (world.low + world.high) * .5;
  Bounds box;
  for (auto &f : model) {
    f = {basis.camera(f.a - p), basis.camera(f.b - p), basis.camera(f.c - p)};
    box.extend(f.a);
    box.extend(f.b);
    box.extend(f.c);
  }
  Point size = box.high - box.low, mid = (box.high + box.low) * .5;
  const double step = max(size.x / a.w, size.y / a.h);
  ensure(step > 0 && std::isfinite(step), "no projected extent");
  const double scale = (1. - 2. * a.margin) / step;
  view.scale = scale;
  view.center = p + basis.right * mid.x + basis.up * mid.y + basis.eye * mid.z;
  double depth = max({size.z, size.x, size.y});
  const double inv = 1. / (scale * a.n * depth);
  const int height = a.h * a.n;
  auto screen = [&](Point q) {
    return Point{((q.x - mid.x) * scale + .5 * a.w) * a.n - .5,
                 ((mid.y - q.y) * scale + .5 * a.h) * a.n - .5, (q.z - mid.z) / depth};
  };
  if (a.area)
    view.exact.reserve(model.size());
  else
    all.reserve(model.size());
  std::array<int, 256> channels{};
  if (faceColors)
    for (int i = 0; i < 256; ++i)
      channels[size_t(i)] = linear(i);
  for (const auto &f : model) {
    const auto n = (f.b - f.a).cross(f.c - f.a);
    double length = std::sqrt(n.dot(n));
    if (!(length > 0)) {
      ++view.empty;
      continue;
    }
    if (std::abs(n.z) <= length * 1.e-14) {
      ++view.parallel;
      continue;
    }
    Color paint;
    if (faceColors) {
      size_t start = size_t(&f - model.data()) * 3;
      paint = {channels[faceColors[start]], channels[faceColors[start + 1]],
               channels[faceColors[start + 2]]};
    } else
      paint = tint(n * (1. / length), a);
    Point u = screen(f.a), v = screen(f.b), w = screen(f.c);
    if (a.area) {
      for (auto *q : {&u, &v, &w}) {
        q->x += .5;
        q->y += .5;
      }
      double signed_area = (v.x - u.x) * (w.y - u.y) - (w.x - u.x) * (v.y - u.y);
      if (std::abs(signed_area) < 1.e-13) {
        ++view.thin;
        continue;
      }
      if (signed_area < 0)
        std::swap(v, w);
      double dx = -n.x / n.z * inv, dy = n.y / n.z * inv;
      view.exact.push_back({u, v, w, dx, dy, u.z - u.x * dx - u.y * dy, paint});
      continue;
    }
    if (v.y < u.y)
      std::swap(u, v);
    if (w.y < v.y)
      std::swap(w, v);
    if (v.y < u.y)
      std::swap(u, v);
    Tri t;
    t.y0 = first_sample(u.y, height);
    t.y1 = first_sample(w.y, height);
    if (t.y0 >= t.y1) {
      ++view.thin;
      continue;
    }
    t.change = first_sample(v.y, height);
    t.side = Edge(u, w);
    t.first = Edge(u, v);
    t.last = Edge(v, w);
    t.dx = (-n.x / n.z) * inv;
    t.dy = (n.y / n.z) * inv;
    t.z0 = u.z - t.dx * u.x - t.dy * u.y;
    t.tint = paint;
    int i = int(all.size());
    all.push_back(t);
    const int first = t.y0 / (Band * a.n), end = (t.y1 - 1) / (Band * a.n);
    view.links += size_t(end + 1 - first);
    ensure(view.links <= (1u << 24), "geometry too large for binning");
    for (int k = first; k <= end; ++k) {
      ensure(view.bins[k].size() < 262144, "too many triangles in a screen band");
      view.bins[k].push_back(i);
    }
  }
  ensure(!all.empty() || !view.exact.empty(), "no projected triangle covers a sample row");
  return view;
}
} // namespace facet
