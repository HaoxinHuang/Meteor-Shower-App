"""What a worker process of the app does first."""
import multiprocessing
import os
import threading


def full_speed():
    """Ask Windows to run this process at full speed; for the workers of a pool: ProcessPoolExecutor(n, initializer=full_speed).

    Windows 11 decides by itself which processes without a window it slows down ("power throttling"): they get the slow cores of a
    processor with two kinds of cores, while the fast ones stay half idle.  Measured on an i7-14700F with 4 busy workers: E-cores 100 %, P-cores
    50 %, each worker 0.7-0.8 of a core; after this call 0.99 of a core and 1.7 times the work.  The call says "do not throttle this process";
    its priority stays as it is, and no setting of the PC is changed.  It must be made in every process: child processes do not inherit it.
    Other systems, and Windows before 10: nothing happens."""
    end_with_main()                                             # (in a worker: it ends with its job, also when only the job was stopped from outside)
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):                              # PROCESS_POWER_THROTTLING_STATE
        _fields_ = [("version", wintypes.ULONG), ("control", wintypes.ULONG), ("state", wintypes.ULONG)]
    try:
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        s = State(1, 1, 0)                                      # control: execution speed; state 0: never throttled
        k.SetProcessInformation(k.GetCurrentProcess(), 4, ctypes.byref(s), ctypes.sizeof(s))        # 4 = ProcessPowerThrottling
    except (AttributeError, OSError):
        pass


def end_with_main():
    """A worker process ends when its main process has ended, also when that was stopped from outside (Task Manager, no memory).  Else it would
    wait for ever and keep the base picture open, so that no other program can save it."""
    main = multiprocessing.parent_process()
    if main is not None:
        threading.Thread(target=lambda: (main.join(), os._exit(1)), daemon=True).start()
