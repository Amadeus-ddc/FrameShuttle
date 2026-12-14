// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>
#if defined(__cplusplus)
extern "C" {
#endif
// 64-bit Windows, default alignment. Pointers and UTF-16 strings are borrowed
// for the duration of the call. Stored doubles report elapsed milliseconds.
typedef struct FacetReceipt1 {
  uint64_t triangles, raster, png_bytes;
  uint32_t width, height, channels, grid, workers, binary;
  double load, project, visibility, compress, publish, total;
  char sha256[65];
  char error[223];
} FacetReceipt1;
typedef int (*FacetFirstProc1)(int argc, const wchar_t *const *argv, FacetReceipt1 *receipt,
                               size_t bytes);
#if defined(__cplusplus)
}
static_assert(sizeof(FacetReceipt1) == 384 && sizeof(void *) == 8, "Windows x64 required");
#endif
