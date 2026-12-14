// SPDX-License-Identifier: GPL-3.0-or-later
// FacetPrint. A direct, fixed-contract illustration renderer for STL geometry.
// No external renderer, precomputed picture, material graph, or project profile.
#include "stl.hpp"
#include "envelope.hpp"
#include "publish.hpp"
#include "integrate.hpp"
namespace facet {
inline void display_path(const fs::path &path) {
  const auto u = path.u8string();
  std::printf("FACET_READY %s\n", u.c_str());
}
int render(int argc, wchar_t **argv) {
  auto t = Clock::now();
  auto a = parse(argc, argv);
  bool binary = false;
  auto model = read_stl(a.input, binary);
  const size_t faces = model.size();
  double load = elapsed(t);
  auto view = prepare(model, a);
  vector<Face>().swap(model);
  double projected = elapsed(t);
  area::Crew team;
  Surface output(view, a);
  if (a.area)
    view.links = area::render(output, team);
  else
    output.draw();
  double beauty = elapsed(t);
  auto encoded = png(a, output.rgb, team);
  double compressed = elapsed(t);
  auto sha = checksum(encoded.data(), encoded.size());
  publish(a.output, encoded);
  double saved = elapsed(t);
  std::printf(
      "FACET_DATA "
      "{\"faces\":%zu,\"format\":\"%s\",\"raster_faces\":%zu,\"empty\":%d,\"edge_on\":%d,\"subrow_"
      "miss\":%d,"
      "\"bins\":%zu,\"width\":%d,\"height\":%d,\"grid\":%d,\"threads\":%d,\"channels\":%d,\"png_"
      "bytes\":%zu,"
      "\"sha256\":\"%s\",\"px_per_unit\":%.15g,\"center\":[%.15g,%.15g,%.15g],\"read_ms\":%.6f,"
      "\"project_ms\":%.6f,"
      "\"visibility_ms\":%.6f,\"compress_ms\":%.6f,\"write_ms\":%.6f,\"internal_ms\":%.6f}\n",
      faces, binary ? "binary" : "ascii", (a.area ? view.exact.size() : view.triangles.size()),
      view.empty, view.parallel, view.thin, view.links, a.w, a.h, a.area ? 0 : a.n, a.threads,
      a.transparent ? 4 : 3, encoded.size(), sha.c_str(), view.scale, view.center.x, view.center.y,
      view.center.z, load, projected - load, beauty - projected, compressed - beauty,
      saved - compressed, saved);
  display_path(a.output);
  return 0;
}
} // namespace facet
int wmain(int argc, wchar_t **argv) {
  if (argc < 2 || (argc == 2 && std::wstring(argv[1]) == L"--help")) {
    std::puts("FacetPrint model.stl [--out new.png] [--size W H] [--aa N | --area] [--threads T]\n"
              "  [--azimuth degrees] [--elevation degrees] [--margin fraction]\n"
              "  [--key X Y Z] [--paper RRGGBB] [--transparent] [--compression 0..9]\n"
              "  [--shadow RRGGBB] [--mid RRGGBB] [--light RRGGBB]\n"
              "STL geometry, Z up, orthographic camera, opaque two-sided faceted shading.\n"
              "N x N box-filtered subpixels or analytic area (grid=0). No original materials, cast "
              "shadows or textures.\n"
              "All three color controls may be set to the same hex color for a solid shape.");
    return argc < 2 ? 1 : 0;
  }
  try {
    SetPriorityClass(GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS);
    return facet::render(argc, argv);
  } catch (const std::exception &e) {
    std::fprintf(stderr, "FACET_ERROR %s\n", e.what());
    return 2;
  } catch (...) {
    std::fputs("FACET_ERROR unhandled condition\n", stderr);
    return 3;
  }
}
