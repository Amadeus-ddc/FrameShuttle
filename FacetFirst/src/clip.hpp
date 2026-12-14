// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "lens.hpp"
#include <numeric>
namespace facet::area {
struct XY {
  double x, y;
};
inline XY planar(Point p) { return {p.x, p.y}; }
struct Half {
  double a, b, c;
  double evaluate(XY p) const { return a * p.x + b * p.y + c; }
  static Half edge(Point u, Point v) { return {u.y - v.y, v.x - u.x, u.x * v.y - u.y * v.x}; }
};
struct Rect {
  double x0, x1, y0, y1, z0, z1;
  explicit Rect(const Projected &p)
      : x0(min({p.a.x, p.b.x, p.c.x})), x1(max({p.a.x, p.b.x, p.c.x})),
        y0(min({p.a.y, p.b.y, p.c.y})), y1(max({p.a.y, p.b.y, p.c.y})),
        z0(min({p.a.z, p.b.z, p.c.z})), z1(max({p.a.z, p.b.z, p.c.z})) {}
  void include(const Rect &r) {
    x0 = min(x0, r.x0);
    x1 = max(x1, r.x1);
    y0 = min(y0, r.y0);
    y1 = max(y1, r.y1);
    z0 = min(z0, r.z0);
    z1 = max(z1, r.z1);
  }
  bool potential(const Rect &other) const {
    return other.x1 > x0 && other.x0 < x1 && other.y1 > y0 && other.y0 < y1 &&
           other.z1 + 2.e-12 >= z0;
  }
};
struct Tree {
  struct Node {
    Rect box;
    size_t start, end;
    int left = -1, right = -1;
  };
  const vector<Projected> &faces;
  vector<Rect> bounds;
  vector<int> order;
  vector<Node> nodes;
  int build(size_t first, size_t last) {
    Rect box = bounds[order[first]];
    for (size_t i = first + 1; i < last; ++i)
      box.include(bounds[order[i]]);
    int index = int(nodes.size());
    nodes.push_back({box, first, last});
    if (last - first > 6) {
      size_t middle = first + (last - first) / 2;
      const bool horizontal = box.x1 - box.x0 >= box.y1 - box.y0;
      std::nth_element(order.begin() + first, order.begin() + middle, order.begin() + last,
                       [&](int i, int j) {
                         const Rect &a = bounds[i];
                         const Rect &b = bounds[j];
                         double u = horizontal ? a.x0 + a.x1 : a.y0 + a.y1;
                         double v = horizontal ? b.x0 + b.x1 : b.y0 + b.y1;
                         return u < v || (u == v && i < j);
                       });
      int left = build(first, middle), right = build(middle, last);
      if (nodes[left].box.z1 < nodes[right].box.z1)
        std::swap(left, right);
      nodes[index].left = left;
      nodes[index].right = right;
    }
    return index;
  }
  explicit Tree(const View &v) : faces(v.exact), order(faces.size()) {
    ensure(!faces.empty(), "no area triangles");
    std::iota(order.begin(), order.end(), 0);
    bounds.reserve(faces.size());
    nodes.reserve(faces.size() / 2 + 8);
    for (const auto &t : faces)
      bounds.emplace_back(t);
    build(0, order.size());
  }
};
// All fragments stay convex. When a fragment has more than 16 vertices,
// split it into a fan before another 4-plane subtraction can be applied.
struct Poly {
  XY p[24];
  int n = 0;
  Poly() = default;
  Poly(const Poly &b) : n(b.n) { std::memcpy(p, b.p, sizeof(XY) * n); }
  Poly &operator=(const Poly &b) {
    if (this != &b) {
      n = b.n;
      std::memcpy(p, b.p, sizeof(XY) * n);
    }
    return *this;
  }
  Poly(XY a, XY b, XY c) : n(3) {
    p[0] = a;
    p[1] = b;
    p[2] = c;
  }
  void add(XY v) {
    if (n && v.x == p[n - 1].x && v.y == p[n - 1].y)
      return;
    ensure(n < 24, "polygon limit");
    p[n++] = v;
  }
  bool positive() const {
    if (n < 3)
      return false;
    double s = 0;
    for (int i = 1; i + 1 < n; ++i) {
      s += (p[i].x - p[0].x) * (p[i + 1].y - p[0].y) - (p[i].y - p[0].y) * (p[i + 1].x - p[0].x);
    }
    return s > 1.e-14;
  }
};
inline void keep(vector<Poly> &out, const Poly &q) {
  if (!q.positive())
    return;
  ensure(out.size() < 16384, "excessive occlusion fragmentation; try sample-grid mode");
  if (q.n <= 16)
    out.push_back(q);
  else
    for (int i = 1; i + 1 < q.n; ++i)
      out.emplace_back(q.p[0], q.p[i], q.p[i + 1]);
}
inline int sign_mask(const Poly &p, const Half &h, double *ds) {
  bool in = false, out = false;
  for (int i = 0; i < p.n; ++i) {
    double f = h.evaluate(p.p[i]);
    ds[i] = f;
    in |= f > 0;
    out |= f < 0;
  }
  return int(in) + 2 * int(out);
}
inline void split(const Poly &p, const double *ds, Poly &pos, Poly &neg) {
  int j = p.n - 1;
  for (int i = 0; i < p.n; j = i++) {
    double a = ds[j], b = ds[i];
    if ((a > 0 && b < 0) || (a < 0 && b > 0)) {
      const double k = a / (a - b);
      const auto l = p.p[j], r = p.p[i];
      XY crossing{l.x + (r.x - l.x) * k, l.y + (r.y - l.y) * k};
      pos.add(crossing);
      neg.add(crossing);
    }
    if (b >= 0)
      pos.add(p.p[i]);
    if (b <= 0)
      neg.add(p.p[i]);
  }
}
// Clip a fragment of A against the polygon where B hides it. If the
// intersection proves empty later, discard any gratuitous subdivisions.
inline bool subtract(const Poly &p, const Half *planes, int count, vector<Poly> &output) {
  const auto mark = output.size();
  double distances[24];
  Poly front;
  const Poly *cur = &p;
  for (int j = 0; j < count; ++j) {
    int mask = sign_mask(*cur, planes[j], distances);
    if (!(mask & 1)) {
      output.resize(mark);
      return false;
    }
    if (mask == 3) {
      Poly inside, outside;
      split(*cur, distances, inside, outside);
      keep(output, outside);
      front = inside;
      cur = &front;
    }
  }
  if (!cur->positive()) {
    output.resize(mark);
    return false;
  }
  return true;
}
struct Segment {
  XY from, to;
  int owner;
};
struct Visibility {
  const Tree &tree;
  vector<Poly> visible, fresh;
  // Once many disconnected fragments exist, carry only their bounds
  // and stable pool indices past each occluder. A disjoint fragment
  // never needs to be copied or re-clipped. Order remains deterministic.
  struct Cell {
    double x0, x1, y0, y1;
    size_t key;
    Cell(size_t slot, const Poly &p) : x0(p.p[0].x), x1(x0), y0(p.p[0].y), y1(y0), key(slot) {
      for (int i = 1; i < p.n; ++i) {
        x0 = min(x0, p.p[i].x);
        x1 = max(x1, p.p[i].x);
        y0 = min(y0, p.p[i].y);
        y1 = max(y1, p.p[i].y);
      }
    }
    bool misses(const Rect &b) const {
      return x1 <= b.x0 || x0 >= b.x1 || y1 <= b.y0 || y0 >= b.y1;
    }
  };
  vector<Cell> sections, tail;
  vector<size_t> available;
  bool compact = false;
  bool alive() const { return compact ? !sections.empty() : !visible.empty(); }
  void cut_active(const Half *h, int count, const Rect &r) {
    if (!compact) {
      compact = true;
      for (size_t k = 0; k < visible.size(); ++k)
        sections.emplace_back(k, visible[k]);
    }
    work += sections.size();
    ensure(work < 12500000, "occlusion complexity limit; try sample-grid mode");
    tail.clear();
    for (const Cell &entry : sections) {
      if (entry.misses(r)) {
        tail.push_back(entry);
        continue;
      }
      fresh.clear();
      if (!subtract(visible[entry.key], h, count, fresh)) {
        tail.push_back(entry);
        continue;
      }
      available.push_back(entry.key);
      for (const auto &part : fresh) {
        size_t key = visible.size();
        if (available.empty())
          visible.push_back(part);
        else {
          key = available.back();
          available.pop_back();
          visible[key] = part;
        }
        tail.emplace_back(key, part);
      }
      ensure(tail.size() <= 16384, "excessive occlusion fragmentation; try sample-grid mode");
    }
    ensure(tail.size() <= 16384, "excessive occlusion fragmentation; try sample-grid mode");
    sections.swap(tail);
  }
  int primary = 0;
  uint64_t work = 0;
  Half boundary[3];
  // Both projected triangles are CCW. Discard a strictly separated pair,
  // retaining all contacts, including the numerically uncertain strip.
  static bool outside(const Half &h, const Projected &q) {
    return h.evaluate(planar(q.a)) < -1.e-7 && h.evaluate(planar(q.b)) < -1.e-7 &&
           h.evaluate(planar(q.c)) < -1.e-7;
  }
  static bool outside(const Half &h, const Rect &q) {
    return h.evaluate({h.a > 0 ? q.x1 : q.x0, h.b > 0 ? q.y1 : q.y0}) < -1.e-7;
  }
  // Exact, common endpoints are on the defining line even when the expanded
  // ax+by+c calculation rounds slightly above zero. Other vertices still
  // require a conservative distance bound before rejecting the pair.
  static bool far_or_shared(const Half &h, Point u, Point v, Point q) {
    return h.evaluate(planar(q)) < -1.e-7 || (q.x == u.x && q.y == u.y) ||
           (q.x == v.x && q.y == v.y);
  }
  static bool gap(const Half &h, Point u, Point v, const Projected &q) {
    return far_or_shared(h, u, v, q.a) && far_or_shared(h, u, v, q.b) &&
           far_or_shared(h, u, v, q.c);
  }
  explicit Visibility(const Tree &b) : tree(b) {}
  void process(int secondary) {
    if (secondary == primary)
      return;
    const auto &a = tree.bounds[primary];
    const auto &b = tree.bounds[secondary];
    if (!a.potential(b))
      return;
    const auto &p = tree.faces[primary];
    const auto &q = tree.faces[secondary];
    if (gap(boundary[0], p.a, p.b, q) || gap(boundary[1], p.b, p.c, q) ||
        gap(boundary[2], p.c, p.a, q))
      return;
    Half dz{q.dx - p.dx, q.dy - p.dy, q.z0 - p.z0};
    double loX = max(a.x0, b.x0), hiX = min(a.x1, b.x1);
    double loY = max(a.y0, b.y0), hiY = min(a.y1, b.y1);
    double low = dz.c + min(dz.a * loX, dz.a * hiX) + min(dz.b * loY, dz.b * hiY);
    double high = dz.c + max(dz.a * loX, dz.a * hiX) + max(dz.b * loY, dz.b * hiY);
    bool same = low >= -2.e-12 && high <= 2.e-12;
    if (same ? secondary > primary : high <= 0.)
      return;
    Half cut[4] = {Half::edge(q.a, q.b), Half::edge(q.b, q.c), Half::edge(q.c, q.a), dz};
    if (gap(cut[0], q.a, q.b, p) || gap(cut[1], q.b, q.c, p) || gap(cut[2], q.c, q.a, p))
      return;
    if (!same && low < 0 && std::abs(dz.a) + std::abs(dz.b) < 1000. && std::abs(dz.c) < 2.e7 &&
        (outside(dz, p) || outside(dz, q)))
      return;
    int limit = (!same && low < 0) ? 4 : 3;
    if (compact || visible.size() >= 12) {
      cut_active(cut, limit, b);
      return;
    }
    fresh.clear();
    if (visible.size() == 1) {
      ensure(++work < 12500000, "occlusion complexity limit; try sample-grid mode");
      if (subtract(visible[0], cut, limit, fresh))
        visible.swap(fresh);
      return;
    }
    work += visible.size();
    ensure(work < 12500000, "occlusion complexity limit; try sample-grid mode");
    for (const Poly &piece : visible) {
      // When one triangle has already split into many fragments,
      // only clip the pieces whose own bounds touch this occluder.
      if (visible.size() >= 6) {
        int i = 0;
        while (i < piece.n && piece.p[i].x <= b.x0)
          ++i;
        if (i == piece.n) {
          fresh.push_back(piece);
          continue;
        }
        i = 0;
        while (i < piece.n && piece.p[i].x >= b.x1)
          ++i;
        if (i == piece.n) {
          fresh.push_back(piece);
          continue;
        }
        i = 0;
        while (i < piece.n && piece.p[i].y <= b.y0)
          ++i;
        if (i == piece.n) {
          fresh.push_back(piece);
          continue;
        }
        i = 0;
        while (i < piece.n && piece.p[i].y >= b.y1)
          ++i;
        if (i == piece.n) {
          fresh.push_back(piece);
          continue;
        }
      }
      if (!subtract(piece, cut, limit, fresh))
        fresh.push_back(piece);
    }
    visible.swap(fresh);
  }
  void visit(int node) {
    const auto &p = tree.nodes[node];
    if (!tree.bounds[primary].potential(p.box))
      return;
    for (const auto &h : boundary)
      if (outside(h, p.box))
        return;
    if (p.left < 0) {
      for (size_t i = p.start; i < p.end && alive(); ++i)
        process(tree.order[i]);
    } else {
      visit(p.left);
      if (alive())
        visit(p.right);
    }
  }
  void draw(int id, vector<Segment> &out) {
    primary = id;
    auto &f = tree.faces[id];
    boundary[0] = Half::edge(f.a, f.b);
    boundary[1] = Half::edge(f.b, f.c);
    boundary[2] = Half::edge(f.c, f.a);
    visible.clear();
    sections.clear();
    available.clear();
    compact = false;
    visible.emplace_back(planar(f.a), planar(f.b), planar(f.c));
    visit(0);
    const size_t n = compact ? sections.size() : visible.size();
    for (size_t k = 0; k < n; ++k) {
      const auto &p = visible[compact ? sections[k].key : k];
      for (int i = 0, j = p.n - 1; i < p.n; j = i++) {
        if (p.p[j].y != p.p[i].y)
          out.push_back({p.p[j], p.p[i], id});
      }
    }
  }
};
} // namespace facet::area
