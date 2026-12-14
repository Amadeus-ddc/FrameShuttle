// SPDX-License-Identifier: GPL-3.0-or-later
// One new native launcher, one Python supervisor and one isolated background worker.
// No resident process, shared renderer, scene cache or precomputed image.
#include "platform.hpp"
#include "factory.hpp"
#include "idle.hpp"
#include "jobs.hpp"
static int main_private(int argc, wchar_t **argv) {
  U t0 = ticks();
  if (argc < 2 || !std::wcscmp(argv[1], L"--help")) {
    std::puts("ParallelFirst.exe project.blend [--source-device] [--out folder] [--strict] "
              "[--no-startup-cache]\nParallelFirst.exe --probe");
    return argc < 2 ? 2 : 0;
  }
  need(SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32) != 0,
       "cannot restrict runtime library search");
  Path root = module_dir(), out = root / L"general-jobs";
  bool probe = std::wcscmp(argv[1], L"--probe") == 0, source = false, strict = false, use = true,
       explicitOut = false;
  for (int i = 2; i < argc; i++) {
    W flag = argv[i];
    if (flag == L"--out" && i + 1 < argc && !explicitOut) {
      out = full(argv[++i]);
      explicitOut = true;
    } else if (flag == L"--source-device" && !source)
      source = true;
    else if (flag == L"--strict" && !strict)
      strict = true;
    else if (flag == L"--no-startup-cache" && use)
      use = false;
    else
      throw std::runtime_error("unexpected argument");
  }
  Path file;
  if (!probe) {
    file = simple(argv[1]);
    need(lower(file.extension().wstring()) == L".blend",
         "a single trusted .blend file is required");
  }
  paused(root);
  auto variable = value(L"BLENDER_EXE");
  auto app = Path(value(L"ProgramFiles")) / L"Blender Foundation" / L"blender.exe";
  if (!variable.empty())
    app = variable;
  else if (!regular(app))
    app = search(L"blender.exe");
  app = simple(app);
  need(same(app.filename().wstring(), L"blender.exe"), "invalid BLENDER_EXE");
  auto python = search(L"python.exe");
  auto runtime = simple(root / L"ParallelControl.py"), gate = simple(root / L"ParallelGate.py");
  wchar_t sys[32768]{};
  auto n = GetSystemDirectoryW(sys, 32768);
  need(n > 0 && n < 32768, "missing system path");
  auto smi = simple(Path(sys) / L"nvidia-smi.exe");
  simple(root / L"FirstNative.py");
  simple(root / L"general" / L"inside.py");
  SetLastError(0);
  HANDLE mutex = CreateMutexW(nullptr, TRUE, L"Local\\FrameShuttle_Workstation_v1");
  DWORD err = GetLastError();
  Handle lock(mutex);
  idle(lock && err != ERROR_ALREADY_EXISTS, "a FrameShuttle job is active");
  reserve_disk(app.root_path());
  if (!probe) {
    if (!present(out)) {
      simple(out.parent_path(), true);
      need(CreateDirectoryW(out.c_str(), nullptr), "output parent missing or not writable");
    }
    out = simple(out, true);
    reserve_disk(out);
  }
  Workstation state;
  Path prefix;
  S msg = "disabled";
  U verified = t0;
  std::thread prepare([&]() {
    if (use)
      try {
        prefix = cache(root, app);
        msg = "verified";
      } catch (const std::exception &e) {
        msg = e.what();
      } catch (...) {
        msg = "invalid";
      }
    verified = ticks();
  });
  try {
    state.sample(app, strict);
  } catch (...) {
    prepare.join();
    throw;
  }
  U ready = ticks();
  prepare.join();
  paused(root);
  if (probe) {
    std::printf(
        "probe default_modules=%s idle_window=%lu guard_ms=%.2f cache_ms=%.2f elapsed_ms=%.2f\n",
        msg.c_str(), state.pid, (ready - t0) * 1000. / hz(), (verified - t0) * 1000. / hz(),
        (ticks() - t0) * 1000. / hz());
    return 0;
  }
  auto home = new_dir(out);
  auto env = variables();
  env[L"PYTHONUTF8"] = L"1";
  env[L"PYTHONDONTWRITEBYTECODE"] = L"1";
  env[L"PYTHONIOENCODING"] = L"utf-8";
  auto childEnv = factory(env, home, prefix);
  auto id = random_id();
  std::vector<W> args{app.wstring(), L"-b", L"--factory-startup", L"--disable-autoexec"};
  if (!prefix.empty())
    args.push_back(L"--python-use-system-env");
  args.insert(args.end(), {L"--python-exit-code", L"11", L"-P", gate.wstring(), L"--",
                           (home / L"job.json").wstring(), id});
  Tree tree;
  paused(root);
  Child meter(tree,
              {smi.wstring(), L"-i", L"0",
               L"--query-gpu=timestamp,memory.used,utilization.gpu,temperature.gpu,power.draw,"
               L"clocks.current.sm",
               L"--format=csv,nounits", L"-lms", L"150"},
              home, env, home / L"blender-gpu.csv");
  const U before = ticks();
  Child worker(tree, args, home, childEnv, home / L"blender.log", true);
  env[L"FIRSTRENDER_PARALLEL_ID"] = id;
  env[L"FRAMESHUTTLE_LAUNCH_PID"] = num(GetCurrentProcessId());
  env[L"FRAMESHUTTLE_PYTHON"] = python.wstring();
  Child supervisor(tree,
                   {python.wstring(),
                    L"-B",
                    L"-u",
                    runtime.wstring(),
                    file.wstring(),
                    home.wstring(),
                    num(worker.pid),
                    source ? L"source" : L"optix",
                    num(strict),
                    num(t0),
                    num(before),
                    num(hz()),
                    num(state.pid),
                    num(state.start),
                    num(state.used),
                    num(state.front),
                    num(state.input),
                    prefix.empty() ? L"-" : prefix.wstring(),
                    num(ready),
                    num(verified),
                    num(use)},
                   root, env, {});
  HANDLE children[]{supervisor.p.h, worker.p.h};
  bool finished = false;
  for (;;) {
    DWORD r = WaitForMultipleObjects(finished ? 1 : 2, children, FALSE, 200);
    if (r == WAIT_OBJECT_0) {
      auto code = supervisor.code();
      if (code == 0 || code == 3)
        need(finished, "early supervisor exit");
      return int(code);
    }
    if (r == WAIT_OBJECT_0 + 1 && !finished) {
      U end = ticks();
      auto ret = worker.code();
      meter.end();
      signal_exit(home, ret, end);
      finished = true;
    } else
      need(r == WAIT_TIMEOUT, "child wait failed");
    if (!finished)
      paused(root);
  }
}
int wmain(int n, wchar_t **args) {
  try {
    return main_private(n, args);
  } catch (const Busy &e) {
    std::fprintf(stderr, "Paused: %s\n", e.what());
    return 2;
  } catch (const std::exception &e) {
    std::fprintf(stderr, "ParallelFirst: %s\n", e.what());
    return 1;
  } catch (...) {
    std::fputs("ParallelFirst: unsupported input\n", stderr);
    return 1;
  }
}
