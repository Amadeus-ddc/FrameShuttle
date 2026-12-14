// SPDX-License-Identifier: GPL-3.0-or-later
// Same geometry, image and safety contract as the standalone FacetPrint renderer.
// No preference changes, background service, persistent worker or input cache.
#include "FacetFirst.h"
#include "stl.hpp"
#include "publish.hpp"
namespace facet {
static void draw_file(int argc, const wchar_t *const *argv, FacetReceipt1 &r) {
  auto clock = Clock::now();
  ensure(argv && argc >= 4 && argc <= 48, "invalid argument count");
  wchar_t *mutable_args[48]{};
  for (int i = 0; i < argc; ++i) {
    const auto s = argv[i];
    ensure(s && *s && wcslen(s) < 32767, "invalid argument");
    mutable_args[i] = const_cast<wchar_t *>(s);
  }
  ensure(!std::wcscmp(argv[2], L"--out"), "specify --out immediately after the input");
  for (int i = 3; i < argc; ++i)
    ensure(std::wcscmp(argv[i], L"--out") != 0, "duplicate --out");
  auto settings = parse(argc, mutable_args);
  bool binary = false;
  auto mesh = read_stl(settings.input, binary);
  r.triangles = mesh.size();
  r.binary = uint32_t(binary);
  r.width = settings.w;
  r.height = settings.h;
  r.channels = settings.transparent ? 4 : 3;
  r.workers = settings.threads;
  r.grid = settings.area ? 0 : settings.n;
  r.load = elapsed(clock);
  auto view = prepare(mesh, settings);
  vector<Face>().swap(mesh);
  double projected = elapsed(clock);
  r.raster = settings.area ? view.exact.size() : view.triangles.size();
  area::Crew team;
  Surface picture(view, settings);
  if (settings.area)
    area::render(picture, team);
  else
    picture.draw();
  double resolved = elapsed(clock);
  auto image = png(settings, picture.rgb, team);
  double encoded = elapsed(clock);
  auto sha = checksum(image.data(), image.size());
  ensure(sha.size() == 64, "SHA256 failed");
  r.png_bytes = image.size();
  r.project = projected - r.load;
  r.visibility = resolved - projected;
  r.compress = encoded - resolved;
  publish(settings.output, image);
  std::memcpy(r.sha256, sha.c_str(), 65);
  r.total = elapsed(clock);
  r.publish = r.total - encoded;
}
} // namespace facet
extern "C" __declspec(dllexport) int FacetFirst1(int argc, const wchar_t *const *argv,
                                                 FacetReceipt1 *r, size_t bytes) noexcept {
  if (!r || bytes != sizeof(FacetReceipt1))
    return -1;
  *r = FacetReceipt1{};
  try {
    facet::draw_file(argc, argv, *r);
    return 0;
  } catch (const std::exception &e) {
    std::snprintf(r->error, sizeof(r->error), "%s", e.what());
    return 2;
  } catch (...) {
    std::snprintf(r->error, sizeof(r->error), "unhandled condition");
    return 3;
  }
}
