"""Measure the real workloads on the data already stored under III_HOME.

    python -m investintel.bench [--universe nifty500] [--portfolio main]

Every figure is a wall-clock measurement on this machine; nothing is
estimated. Network time is excluded by running with refresh disabled (the
cold-scan figure in docs/PERFORMANCE.md was measured separately with the
network). Memory is the process's peak working set so far (cumulative across the
steps, since a peak never goes down).
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time

from . import db
from .prices import PriceStore


def peak_mb() -> float | None:
    """Peak working set of this process (Windows), else peak RSS where available."""
    try:
        if sys.platform.startswith("win"):
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return None
            return round(pmc.PeakWorkingSetSize / 1e6, 1)
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e3, 1)
    except Exception:  # noqa: BLE001  memory is reported when it can be measured
        return None


def _t(fn):
    t = time.perf_counter()
    out = fn()
    return out, round(time.perf_counter() - t, 2), peak_mb()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="nifty500")
    ap.add_argument("--portfolio", default="main")
    a = ap.parse_args(argv)
    conn = db.connect()
    store = PriceStore(conn)
    syms = [r[0] for r in conn.execute("SELECT symbol FROM price_meta WHERE status='ok' AND symbol LIKE '%.NS' "
                                       "ORDER BY symbol")]
    res = {"machine": f"{platform.system()} {platform.release()}, {platform.processor()}",
           "python": sys.version.split()[0], "stored_symbols": len(syms), "results": {}}
    t = time.perf_counter()
    subprocess.run([sys.executable, "-m", "investintel", "doctor"], capture_output=True, check=False)
    res["results"]["cli_startup_doctor_s"] = round(time.perf_counter() - t, 2)

    from .technicals import analysis as ta
    bench = store.frame("^NSEI")
    sample = syms[:100]
    _, s, m = _t(lambda: [ta.analyse(store.frame(x), benchmark=bench) for x in sample])
    res["results"]["technicals_100_stocks"] = {"seconds": s, "per_stock_ms": round(s / max(len(sample), 1) * 1000, 1),
                                              "process_peak_mb_so_far": m}

    from .profile import load
    from .screener import pipeline
    out, s, m = _t(lambda: pipeline.Screener(conn, store, profile=load(conn)).run(
        a.universe, "qarp", refresh=False, record=False))
    res["results"]["screen_warm_no_network"] = {"universe": a.universe, "seconds": s, "process_peak_mb_so_far": m,
                                                "coverage": out.to_dict()["coverage"]["statement"]}

    from .agents import context, orchestrator
    out, s, m = _t(lambda: orchestrator.run(context.ResearchContext(conn, portfolio=a.portfolio, refresh=False,
                                                                    universe=a.universe), shortlist=6,
                                            record=False))
    res["results"]["research_run_warm_no_network"] = {"seconds": s, "process_peak_mb_so_far": m,
                                                      "instruments": len(out["decisions"])}
    rows = conn.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    res["results"]["price_rows_stored"] = rows
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
