// SPDX-License-Identifier: GPL-3.0-or-later
// Typed in-process API for live 3D geometry. No file access inside this entry.
#include "stl.hpp"
#include "publish.hpp"
namespace facet {
struct Request {
  uint32_t bytes, width, height, grid, workers, compression, transparent, custom;
  uint32_t colors[4]; // dark, midtone, light and paper, 0xRRGGBB
  double margin, azimuth, elevation, key[3];
};
struct Report {
  uint64_t bytes;
  double conversion, projection, visibility, compression, elapsed;
  char error[192];
};
static_assert(sizeof(Request) == 96 && sizeof(Report) == 240 && sizeof(void *) == 8);
Settings configuration(const Request &r) {
  Settings s;
  ensure(r.bytes == sizeof(r), "unsupported API layout");
  ensure(r.width >= 16 && r.width <= 8192 && r.height >= 16 && r.height <= 8192 &&
             uint64_t(r.width) * r.height <= 16777216,
         "resolution out of range");
  s.w = int(r.width);
  s.h = int(r.height);
  ensure(r.grid <= 256 && r.workers >= 1 && r.workers <= 16 && r.compression <= 9 &&
             r.custom <= 1 && r.transparent <= 1,
         "invalid limits");
  s.area = r.grid == 0;
  s.n = s.area ? 1 : int(r.grid);
  s.threads = int(r.workers);
  s.level = int(r.compression);
  s.transparent = (r.transparent != 0);
  for (unsigned v : r.colors)
    ensure(v <= 0xffffffu, "invalid color");
  s.dark = color(r.colors[0]);
  s.midtone = color(r.colors[1]);
  s.light = color(r.colors[2]);
  s.paper = color(r.colors[3]);
  ensure(r.margin >= 0 && r.margin <= .49 && std::abs(r.azimuth) <= 360 &&
             std::abs(r.elevation) <= 90,
         "view outside supported range");
  s.margin = r.margin;
  s.azimuth = r.azimuth;
  s.elevation = r.elevation;
  s.direction = Point{r.key[0], r.key[1], r.key[2]}.unit();
  return s;
}
extern "C" __declspec(dllexport) int FacetDraw1(const Request *req, const float *xyz, size_t n,
                                                const int32_t *triangles, size_t m,
                                                const uint8_t *colors, size_t color_bytes,
                                                uint8_t *result, size_t capacity,
                                                Report *report) noexcept {
  if (!report)
    return -1;
  *report = Report{};
  try {
    auto t = Clock::now();
    ensure(req && xyz && triangles && result && n >= 3 && n <= 3 * MaxTriangles && m > 0 &&
               m <= MaxTriangles,
           "invalid geometry buffers");
    auto opt = configuration(*req);
    ensure(req->custom ? (colors && color_bytes == 3 * m) : (!colors && color_bytes == 0),
           "bad per-face color storage");
    vector<Face> model;
    model.reserve(m);
    auto point = [&](int32_t id) {
      ensure(id >= 0 && size_t(id) < n, "vertex index out of range");
      auto q = xyz + 3 * id;
      return checked(q[0], q[1], q[2]);
    };
    for (size_t i = 0; i < m; ++i) {
      const auto p = triangles + 3 * i;
      model.push_back({point(p[0]), point(p[1]), point(p[2])});
    }
    double read = elapsed(t);
    auto view = prepare(model, opt, colors);
    vector<Face>().swap(model);
    double project = elapsed(t);
    area::Crew team;
    Surface sheet(view, opt);
    if (opt.area)
      area::render(sheet, team);
    else
      sheet.draw();
    double raster = elapsed(t);
    auto bytes = png(opt, sheet.rgb, team);
    ensure(capacity >= bytes.size(), "PNG destination too small");
    std::memcpy(result, bytes.data(), bytes.size());
    double done = elapsed(t);
    report->bytes = bytes.size();
    report->conversion = read;
    report->projection = project - read;
    report->visibility = raster - project;
    report->compression = done - raster;
    report->elapsed = done;
    return 0;
  } catch (const std::exception &e) {
    std::snprintf(report->error, sizeof(report->error), "%s", e.what());
    return 1;
  } catch (...) {
    std::snprintf(report->error, sizeof(report->error), "unknown failure");
    return 2;
  }
}
} // namespace facet
