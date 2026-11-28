"""État GPU NVIDIA via NVML (nvidia-ml-py)."""


class GpuMonitor:
    def __init__(self):
        self._nv = None
        self._h = None
        self.name = "GPU NVIDIA non détecté"
        try:
            import pynvml
            pynvml.nvmlInit()
            self._h = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(self._h)
            self.name = name.decode() if isinstance(name, bytes) else name
            self._nv = pynvml
        except Exception:
            self._nv = None

    def text(self) -> str:
        if not self._nv:
            return self.name
        try:
            nv = self._nv
            util = nv.nvmlDeviceGetUtilizationRates(self._h).gpu
            temp = nv.nvmlDeviceGetTemperature(self._h, nv.NVML_TEMPERATURE_GPU)
            return f"{self.name} · {util}% · {temp}°C"
        except Exception:
            return self.name
