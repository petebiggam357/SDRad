"""SDRad — Effortless normal-radio SDR receiver & chatter scanner for Nooelec RTL-SDR."""

import os

# Keep OpenBLAS/OMP single-threaded so small real-time DSP blocks never stall on multi-core barriers
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

__version__ = "0.0.1-alpha"
__app_name__ = "SDRad"
