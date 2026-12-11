"""Background sampling thread that records a sensor timeline on the QPC clock.

Resolution limits (also written into the timeline):
- every value is an average or a snapshot per sampling interval (default
  250 ms); a 10 ms frame spike cannot be resolved inside one interval;
- NVML updates GPU utilization about every 1/6 s to 1 s depending on the GPU;
- per-core CPU load comes from Windows idle counters over the interval;
- the CPU clock is not available without a kernel driver, so it is not sampled.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import psutil

from framedoctor.domain.timeline import GpuReading, SensorSample, Timeline
from framedoctor.infrastructure.sensors.gpu_nvml import NvmlGpuReader
from framedoctor.infrastructure.sensors.process_activity import ProcessActivityTracker
from framedoctor.infrastructure.windows.perf_info import read_commit_charge
from framedoctor.infrastructure.windows.qpc import qpc_seconds

MB = 1024 * 1024
DEFAULT_PERIOD_S = 0.25
STOP_TIMEOUT_S = 10.0

LIMITATIONS = (
    "sensor values are averages over each sampling interval; spikes shorter than the "
    "interval are smeared across it",
    "NVML refreshes GPU utilization every 1/6 s to 1 s depending on the GPU",
    "CPU clock speed is not sampled (needs a kernel driver)",
    "per-process GPU memory is not reported by the driver under WDDM",
)


class ThreadedSensorSampler:
    def __init__(
        self,
        period_s: float = DEFAULT_PERIOD_S,
        clock: Callable[[], float] = qpc_seconds,
        gpu: NvmlGpuReader | None = None,
        processes: ProcessActivityTracker | None = None,
        use_gpu: bool = True,
    ) -> None:
        if not 0.05 <= period_s <= 5.0:
            raise ValueError("sampling period must be within 0.05..5 s")
        self.period_s = period_s
        self._clock = clock
        self._gpu = gpu if gpu is not None else (NvmlGpuReader() if use_gpu else None)
        self._processes = processes or ProcessActivityTracker()
        self._samples: list[SensorSample] = []
        self._notes: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("sampler already started")
        if self._gpu is not None:
            try:
                self._gpu.open()
                self._notes.append(f"GPU: {self._gpu.device_name}")
            except Exception as exc:  # NVML missing, no NVIDIA driver, ...
                self._notes.append(f"GPU sensors unavailable: {exc}")
                self._gpu = None
        try:
            psutil.cpu_percent(percpu=True)  # first call only sets the baseline
            self._processes.prime(self._clock())
            self._thread = threading.Thread(target=self._run, name="sensor-sampler", daemon=True)
            self._thread.start()
        except BaseException:
            self._close_gpu()
            raise

    def _close_gpu(self) -> None:
        if self._gpu is not None:
            self._notes.extend(self._gpu.notes)
            try:
                self._gpu.close()
            except Exception as exc:
                self._notes.append(f"GPU sensors did not close cleanly: {exc}")
            self._gpu = None

    def stop(self) -> Timeline:
        if self._thread is None:
            raise RuntimeError("sampler not started")
        self._stop.set()
        self._thread.join(timeout=STOP_TIMEOUT_S)
        if self._thread.is_alive():
            # A sensor call is stuck (for example during a driver reset). Shutting
            # NVML down underneath it could block forever, so leave it be.
            self._notes.append("sampler did not stop cleanly; the last samples may be missing")
        else:
            self._close_gpu()
        return Timeline(
            samples=tuple(self._samples),
            period_s=self.period_s,
            limitations=LIMITATIONS + tuple(self._notes),
        )

    def _run(self) -> None:
        last = self._clock()
        deadline = time.perf_counter() + self.period_s
        while not self._stop.is_set():
            # Deadline-based waits keep the period from drifting.
            if self._stop.wait(max(0.0, deadline - time.perf_counter())):
                break  # stopped mid-interval: a partial sample would mix two rates
            # After an overrun, skip the missed ticks instead of firing them back to back.
            deadline = max(deadline + self.period_s, time.perf_counter())
            now = self._clock()
            interval = now - last
            if interval < self.period_s / 2:
                continue  # too short to give meaningful rates; it joins the next interval
            last = now
            try:
                self._samples.append(self._sample(now, interval))
            except Exception as exc:  # keep sampling; record why one sample failed
                if len(self._notes) < 50:
                    self._notes.append(f"sample at {now:.3f} failed: {exc}")

    def _sample(self, now: float, interval: float) -> SensorSample:
        cores = tuple(float(v) for v in psutil.cpu_percent(percpu=True))
        memory = psutil.virtual_memory()
        commit = read_commit_charge()
        processes, faults = self._processes.read(now)
        gpu: GpuReading | None = self._gpu.read() if self._gpu is not None else None
        return SensorSample(
            t_s=now,
            interval_s=interval,
            cpu_per_core_pct=cores,
            ram_used_pct=float(memory.percent),
            ram_available_mb=memory.available / MB,
            commit_used_mb=commit.used_mb,
            commit_limit_mb=commit.limit_mb,
            gpu=gpu,
            top_processes=processes,
            system_hard_faults_per_s=faults,
        )
