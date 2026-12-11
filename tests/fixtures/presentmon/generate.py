"""Regenerate the synthetic PresentMon CSV fixtures in this folder.

Run from the repository root:  uv run python tests/fixtures/presentmon/generate.py

Headers follow PresentMon v2.6.0 (CsvOutput.cpp) for the default layout with
--qpc_time, the --v2_metrics layout, and the --v1_metrics layout. Values are
synthetic: a steady 300 FPS stream with one 9 ms stutter and one frame that was
never displayed, plus a short second swap chain in the same process.
"""

from __future__ import annotations

import csv
from pathlib import Path

HERE = Path(__file__).parent
QPC_FREQ = 10_000_000
QPC_START = 123_456_789_000
STEADY_MS = 1000.0 / 300.0

DEFAULT_QPC_HEADER = [
    "Application", "ProcessID", "SwapChainAddress", "PresentRuntime", "SyncInterval",
    "PresentFlags", "AllowsTearing", "PresentMode", "TimeInQPC", "MsBetweenSimulationStart",
    "MsBetweenPresents", "MsBetweenDisplayChange", "MsInPresentAPI", "MsRenderPresentLatency",
    "MsUntilDisplayed", "CPUStartQPC", "MsBetweenAppStart", "MsCPUBusy", "MsCPUWait",
    "MsGPULatency", "MsGPUTime", "MsGPUBusy", "MsGPUWait", "MsAnimationError", "AnimationTime",
    "MsFlipDelay", "MsAllInputToPhotonLatency", "MsClickToPhotonLatency",
]

V2_HEADER = [
    "Application", "ProcessID", "SwapChainAddress", "PresentRuntime", "SyncInterval",
    "PresentFlags", "AllowsTearing", "PresentMode", "CPUStartTime", "FrameTime", "CPUBusy",
    "CPUWait", "GPULatency", "GPUTime", "GPUBusy", "GPUWait", "DisplayLatency", "DisplayedTime",
    "AnimationError", "AnimationTime", "MsFlipDelay", "AllInputToPhotonLatency",
    "ClickToPhotonLatency",
]

V1_HEADER = [
    "Application", "ProcessID", "SwapChainAddress", "Runtime", "SyncInterval", "PresentFlags",
    "Dropped", "TimeInSeconds", "msInPresentAPI", "msBetweenPresents", "AllowsTearing",
    "PresentMode", "msUntilRenderComplete", "msUntilDisplayed", "msBetweenDisplayChange",
    "msUntilRenderStart", "msGPUActive",
]

MODE = "Hardware: Independent Flip"


def frame_times(count: int = 600, stutter_at: int = 400) -> list[float]:
    times = [STEADY_MS] * count
    times[stutter_at] = 9.0
    return times


def write(name: str, header: list[str], rows: list[dict[str, object]]) -> None:
    with (HERE / name).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "0") for key in header})


def default_qpc_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    t_ms = 0.0
    for i, ft in enumerate(frame_times()):
        t_ms += ft
        displayed = i != 200
        rows.append({
            "Application": "game.exe", "ProcessID": 4242, "SwapChainAddress": "0x000001A2B3C4D5E0",
            "PresentRuntime": "DXGI", "SyncInterval": 0, "PresentFlags": 512, "AllowsTearing": 1,
            "PresentMode": MODE,
            "TimeInQPC": QPC_START + round(t_ms * QPC_FREQ / 1000.0),
            "MsBetweenSimulationStart": f"{ft:.4f}",
            "MsBetweenPresents": f"{ft:.4f}",
            "MsBetweenDisplayChange": f"{ft:.4f}" if displayed else "NA",
            "MsInPresentAPI": "0.2100", "MsRenderPresentLatency": "1.9000",
            "MsUntilDisplayed": "2.5000" if displayed else "NA",
            "CPUStartQPC": QPC_START + round((t_ms - ft + 0.1) * QPC_FREQ / 1000.0),
            "MsBetweenAppStart": f"{ft:.4f}",
            "MsCPUBusy": f"{ft - 0.4:.4f}", "MsCPUWait": "0.4000",
            "MsGPULatency": "0.8000", "MsGPUTime": "2.6000",
            "MsGPUBusy": "2.4000", "MsGPUWait": "0.2000",
            "MsAnimationError": "0.0000", "AnimationTime": f"{t_ms:.4f}", "MsFlipDelay": "NA",
            "MsAllInputToPhotonLatency": "NA", "MsClickToPhotonLatency": "NA",
        })
    # A second, short-lived swap chain in the same process (for example a launcher overlay).
    t_ms = 500.0
    for _ in range(30):
        t_ms += 16.6667
        rows.append({
            "Application": "game.exe", "ProcessID": 4242, "SwapChainAddress": "0x000001A2B3C4FFF0",
            "PresentRuntime": "DXGI", "PresentMode": "Composed: Flip", "SyncInterval": 1,
            "TimeInQPC": QPC_START + round(t_ms * QPC_FREQ / 1000.0),
            "MsBetweenPresents": "16.6667", "CPUStartQPC": QPC_START + round(t_ms * QPC_FREQ / 1000.0),
            "MsUntilDisplayed": "8.0000", "MsBetweenDisplayChange": "16.6667",
        })
    rows.sort(key=lambda r: int(r["TimeInQPC"]))  # type: ignore[arg-type]
    return rows


def v2_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    t_ms = 0.0
    for i, ft in enumerate(frame_times()):
        displayed = i != 200
        rows.append({
            "Application": "game.exe", "ProcessID": 4242, "SwapChainAddress": "0x0000000000ABCDEF",
            "PresentRuntime": "DXGI", "SyncInterval": 0, "PresentFlags": 512, "AllowsTearing": 1,
            "PresentMode": MODE, "CPUStartTime": f"{t_ms:.4f}", "FrameTime": f"{ft:.4f}",
            "CPUBusy": f"{ft - 0.4:.4f}", "CPUWait": "0.4000", "GPULatency": "0.8000",
            "GPUTime": "2.6000", "GPUBusy": "2.4000", "GPUWait": "0.2000",
            "DisplayLatency": "5.1000" if displayed else "NA",
            "DisplayedTime": f"{ft:.4f}" if displayed else "NA",
            "AnimationError": "0.0000", "AnimationTime": f"{t_ms:.4f}", "MsFlipDelay": "NA",
            "AllInputToPhotonLatency": "NA", "ClickToPhotonLatency": "NA",
        })
        t_ms += ft
    return rows


def v1_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    t_s = 1.0
    for i, ft in enumerate(frame_times()):
        t_s += ft / 1000.0
        dropped = i == 200
        rows.append({
            "Application": "game.exe", "ProcessID": 4242, "SwapChainAddress": "0x0000000000ABCDEF",
            "Runtime": "DXGI", "SyncInterval": 0, "PresentFlags": 512, "Dropped": int(dropped),
            "TimeInSeconds": f"{t_s:.6f}", "msInPresentAPI": "0.210", "msBetweenPresents": f"{ft:.3f}",
            "AllowsTearing": 1, "PresentMode": MODE, "msUntilRenderComplete": "1.900",
            "msUntilDisplayed": "0.000" if dropped else "2.500",
            "msBetweenDisplayChange": "0.000" if dropped else f"{ft:.3f}",
            "msUntilRenderStart": "0.800", "msGPUActive": "2.400",
        })
    return rows


def two_process_rows() -> list[dict[str, object]]:
    rows = v2_rows()[:300]
    other = []
    for row in v2_rows()[:120]:
        copy = dict(row)
        copy.update({"Application": "overlay.exe", "ProcessID": 777, "FrameTime": "6.9444"})
        other.append(copy)
    return rows + other


if __name__ == "__main__":
    write("v2_6_default_qpc.csv", DEFAULT_QPC_HEADER, default_qpc_rows())
    write("v2_metrics.csv", V2_HEADER, v2_rows())
    write("v1_metrics.csv", V1_HEADER, v1_rows())
    write("two_processes.csv", V2_HEADER, two_process_rows())
    print("fixtures written to", HERE)
