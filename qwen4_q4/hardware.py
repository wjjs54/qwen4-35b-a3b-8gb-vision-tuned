"""Hardware sensing, asset verification, and commit-safe/elastic-safe resource planning.

Tailored specifically for:
- CPU: Intel Core Ultra 7 270K Plus (8P Lion Cove + 16E Skymont = 24 cores, AVX-VNNI, ~85-92 GB/s DDR5-6400)
- GPU: NVIDIA GeForce RTX 5060 8GB (Blackwell sm_120, 8151 MiB GDDR7 @ 383 GB/s, PCIe Gen5 x8 @ 27.2 GB/s)
- RAM: 48 GiB DDR5-6400 with Windows Commit Limit awareness (typically 3 GiB pagefile -> ~50.5 GiB commit limit)
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from . import ROOT

MIB = 1024 * 1024
GIB = 1024 * MIB
FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

BASALT_MANIFEST_PATH = ROOT / "Configs/basalt_manifest.json"
RUNTIME_MANIFEST_PATH = ROOT / "Configs/runtime_manifest.json"
WARM_PROFILES_DIR = ROOT / "Data/expert_profiles"


class _MemoryStatusEx(C.Structure):
    _fields_ = [
        ("dwLength", C.c_ulong),
        ("dwMemoryLoad", C.c_ulong),
        ("ullTotalPhys", C.c_ulonglong),
        ("ullAvailPhys", C.c_ulonglong),
        ("ullTotalPageFile", C.c_ulonglong),
        ("ullAvailPageFile", C.c_ulonglong),
        ("ullTotalVirtual", C.c_ulonglong),
        ("ullAvailVirtual", C.c_ulonglong),
        ("ullAvailExtendedVirtual", C.c_ulonglong),
    ]


class _ProcessEntry32W(C.Structure):
    _fields_ = [
        ("dwSize", W.DWORD),
        ("cntUsage", W.DWORD),
        ("th32ProcessID", W.DWORD),
        ("th32DefaultHeapID", C.c_size_t),
        ("th32ModuleID", W.DWORD),
        ("cntThreads", W.DWORD),
        ("th32ParentProcessID", W.DWORD),
        ("pcPriClassBase", W.LONG),
        ("dwFlags", W.DWORD),
        ("szExeFile", W.WCHAR * 260),
    ]


class _ProcessMemoryCountersEx2(C.Structure):
    _fields_ = [
        ("cb", W.DWORD),
        ("PageFaultCount", W.DWORD),
        ("PeakWorkingSetSize", C.c_size_t),
        ("WorkingSetSize", C.c_size_t),
        ("QuotaPeakPagedPoolUsage", C.c_size_t),
        ("QuotaPagedPoolUsage", C.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", C.c_size_t),
        ("QuotaNonPagedPoolUsage", C.c_size_t),
        ("PagefileUsage", C.c_size_t),
        ("PeakPagefileUsage", C.c_size_t),
        ("PrivateUsage", C.c_size_t),
        ("PrivateWorkingSetSize", C.c_size_t),
        ("SharedCommitUsage", C.c_ulonglong),
    ]


_INVALID_HANDLE_VALUE = W.HANDLE(-1).value
_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_VM_READ = 0x0010


@dataclass(frozen=True)
class GpuSnapshot:
    name: str
    compute_cap: str
    total_mib: int
    used_mib: int
    free_mib: int
    power_w: float
    temp_c: float
    util_pct: int


@dataclass(frozen=True)
class HostSnapshot:
    total_ram_mib: int
    avail_ram_mib: int
    commit_limit_mib: int
    commit_free_mib: int
    logical_cpus: int
    gpu: GpuSnapshot

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def read_memory_mib() -> tuple[int, int, int, int]:
    """Return (total_ram, avail_ram, commit_limit, commit_free) in MiB via Win32 GlobalMemoryStatusEx."""
    st = _MemoryStatusEx()
    st.dwLength = C.sizeof(st)
    if not C.windll.kernel32.GlobalMemoryStatusEx(C.byref(st)):
        raise OSError("GlobalMemoryStatusEx failed")
    return (
        st.ullTotalPhys // MIB,
        st.ullAvailPhys // MIB,
        st.ullTotalPageFile // MIB,
        st.ullAvailPageFile // MIB,
    )


def find_descendant_pids(root_pid: int, exe_name: str | None = None) -> list[int]:
    """Return descendant PIDs of root_pid (optionally matching exe basename case-insensitively)."""
    k32 = C.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
    k32.CreateToolhelp32Snapshot.restype = W.HANDLE
    k32.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(_ProcessEntry32W)]
    k32.Process32FirstW.restype = W.BOOL
    k32.Process32NextW.argtypes = [W.HANDLE, C.POINTER(_ProcessEntry32W)]
    k32.Process32NextW.restype = W.BOOL
    k32.CloseHandle.argtypes = [W.HANDLE]
    k32.CloseHandle.restype = W.BOOL

    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return []
    children: dict[int, list[int]] = {}
    names: dict[int, str] = {}
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = C.sizeof(entry)
        if k32.Process32FirstW(snap, C.byref(entry)):
            while True:
                pid = int(entry.th32ProcessID)
                ppid = int(entry.th32ParentProcessID)
                children.setdefault(ppid, []).append(pid)
                names[pid] = entry.szExeFile.lower()
                if not k32.Process32NextW(snap, C.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)

    want = exe_name.lower() if exe_name else None
    found: list[int] = []
    stack = list(children.get(int(root_pid), ()))
    seen: set[int] = {int(root_pid)}
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if want is None or names.get(pid) == want:
            found.append(pid)
        stack.extend(children.get(pid, ()))
    return found


def read_process_ws_mib(pid: int) -> tuple[int, int, int] | None:
    """Return (total_ws_mib, private_ws_mib, shared_ws_mib) for pid via Win32 GetProcessMemoryInfo."""
    k32 = C.WinDLL("kernel32", use_last_error=True)
    psapi = C.WinDLL("psapi", use_last_error=True)
    k32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k32.OpenProcess.restype = W.HANDLE
    k32.CloseHandle.argtypes = [W.HANDLE]
    k32.CloseHandle.restype = W.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [W.HANDLE, C.POINTER(_ProcessMemoryCountersEx2), W.DWORD]
    psapi.GetProcessMemoryInfo.restype = W.BOOL

    h = k32.OpenProcess(_PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ, False, int(pid))
    if not h:
        return None
    try:
        pmc = _ProcessMemoryCountersEx2()
        pmc.cb = C.sizeof(pmc)
        if not psapi.GetProcessMemoryInfo(h, C.byref(pmc), pmc.cb):
            return None
        total = pmc.WorkingSetSize // MIB
        priv = pmc.PrivateWorkingSetSize // MIB
        shared = max(0, (pmc.WorkingSetSize - pmc.PrivateWorkingSetSize) // MIB)
        return (int(total), int(priv), int(shared))
    finally:
        k32.CloseHandle(h)


def trim_process_working_set(pid: int) -> bool:
    """Soft-trim a process's Windows Working Set so clean mmap file pages return to Standby RAM.

    Page-locked buffers (CUDA pinned allocations) remain locked; clean read-only file-mapped
    expert pages transition to the Windows Standby List (staying in DDR5 RAM, zero NVMe I/O)
    and immediately become visible in GlobalMemoryStatusEx().ullAvailPhys again.
    """
    k32 = C.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k32.OpenProcess.restype = W.HANDLE
    k32.SetProcessWorkingSetSize.argtypes = [W.HANDLE, C.c_size_t, C.c_size_t]
    k32.SetProcessWorkingSetSize.restype = W.BOOL
    k32.CloseHandle.argtypes = [W.HANDLE]
    k32.CloseHandle.restype = W.BOOL

    h = k32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_QUERY_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        return bool(k32.SetProcessWorkingSetSize(h, C.c_size_t(-1), C.c_size_t(-1)))
    finally:
        k32.CloseHandle(h)


def read_gpu(index: int = 0) -> GpuSnapshot:
    """Query live RTX 5060 telemetry via nvidia-smi."""
    raw = subprocess.check_output(
        [
            "nvidia-smi.exe", "-i", str(index),
            "--query-gpu=name,compute_cap,memory.total,memory.used,memory.free,power.draw,temperature.gpu,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True, timeout=5, creationflags=FLAGS, stderr=subprocess.DEVNULL,
    ).strip()
    parts = [p.strip() for p in raw.split(",")]
    return GpuSnapshot(
        name=parts[0],
        compute_cap=parts[1],
        total_mib=int(parts[2]),
        used_mib=int(parts[3]),
        free_mib=int(parts[4]),
        power_w=float(parts[5]),
        temp_c=float(parts[6]),
        util_pct=int(parts[7]),
    )


def read_gpu_process_vram_mib(pid: int | None = None, index: int = 0) -> dict[int, int]:
    """Query per-PID compute/graphics VRAM usage via nvidia-smi (best-effort on WDDM)."""
    try:
        raw = subprocess.check_output(
            [
                "nvidia-smi.exe", "-i", str(index),
                "--query-compute-apps=pid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            text=True, timeout=4, creationflags=FLAGS, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    usage: dict[int, int] = {}
    for line in raw.splitlines():
        if not line.strip() or "," not in line:
            continue
        p_str, m_str = [x.strip() for x in line.split(",", 1)]
        try:
            p = int(p_str)
            m = int(m_str) if m_str.isdigit() else 0
            if pid is None or p == pid:
                usage[p] = m
        except ValueError:
            continue
    return usage


def probe_host() -> HostSnapshot:
    total_ram, avail_ram, commit_lim, commit_free = read_memory_mib()
    return HostSnapshot(
        total_ram_mib=total_ram,
        avail_ram_mib=avail_ram,
        commit_limit_mib=commit_lim,
        commit_free_mib=commit_free,
        logical_cpus=os.cpu_count() or 24,
        gpu=read_gpu(0),
    )


@lru_cache(maxsize=1)
def basalt_paths() -> dict[str, Path]:
    bm = json.loads(BASALT_MANIFEST_PATH.read_text(encoding="utf-8-sig"))
    rm = json.loads(RUNTIME_MANIFEST_PATH.read_text(encoding="utf-8-sig"))
    runtime_dir = ROOT / "Runtime/Basalt" / Path(bm["archive"]).stem
    return {
        "runtime": runtime_dir,
        "binary": runtime_dir / "bin/basalt.exe",
        "bench_binary": runtime_dir / "bin/basalt-bench.exe",
        "probe_binary": (
            runtime_dir / "bin/basalt-device.exe"
            if (runtime_dir / "bin/basalt-device.exe").exists()
            else runtime_dir / "bin/basalt-probe.exe"
        ),
        "server_py": runtime_dir / "serve/server.py",
        "deps": runtime_dir.parent / "python-deps",
        "cuda_dir": ROOT / rm["llama.cpp"]["directory"],
        "llama_server": ROOT / rm["llama.cpp"]["directory"] / "llama-server.exe",
    }


@lru_cache(maxsize=4)
def _verify_file_sha256(path: Path, expected: str, _size: int, _mtime_ns: int) -> None:
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}: expected {expected[:12]}, got {digest[:12]}")


def verify_basalt_pack(pack_kind: str) -> Path:
    """Validate pinned Basalt executable and .basalt model pack integrity."""
    bm = json.loads(BASALT_MANIFEST_PATH.read_text(encoding="utf-8-sig"))
    if pack_kind not in bm["packs"]:
        raise ValueError(f"Unknown Basalt pack: {pack_kind}")
    spec = bm["packs"][pack_kind]
    pack = ROOT / "Models/Basalt" / spec["revision"][:8] / spec["filename"]
    if not pack.is_file():
        raise FileNotFoundError(f"Missing Basalt model pack: {pack}")
    proof_path = Path(str(pack) + ".verified.json")
    proof = json.loads(proof_path.read_text(encoding="utf-8-sig"))
    st = pack.stat()
    filetime = st.st_mtime_ns // 100 + 116444736000000000
    if (
        st.st_size != spec["bytes"]
        or proof.get("sha256") != spec["sha256"]
        or proof.get("revision") != spec["revision"]
        or proof.get("bytes") != spec["bytes"]
        or proof.get("mtime") != filetime
    ):
        raise ValueError(f"Pack verification stale for {pack.name}; run Fetch-Basalt.ps1")
    paths = basalt_paths()
    exe = paths["binary"]
    if not exe.is_file():
        raise FileNotFoundError(f"Missing Basalt binary: {exe}")
    est = exe.stat()
    _verify_file_sha256(exe, bm["exe_sha256"], est.st_size, est.st_mtime_ns)
    for req in (paths["server_py"], paths["deps"] / "psutil/__init__.py", paths["cuda_dir"] / "cublas64_13.dll"):
        if not req.is_file():
            raise FileNotFoundError(f"Missing runtime dependency: {req}")
    return pack


def verify_gguf_q4(quant_key: str = "UD-Q4_K_XL") -> Path:
    """Locate verified Q4-class GGUF shard 1."""
    manifest_name = "model_manifest.json" if quant_key == "UD-Q4_K_XL" else f"model_manifest_{quant_key}.json"
    manifest = json.loads((ROOT / "Configs" / manifest_name).read_text(encoding="utf-8-sig"))
    shard = ROOT / manifest["artifact_dir"] / manifest["files"][0]["name"]
    if not shard.is_file():
        raise FileNotFoundError(f"Missing GGUF shard: {shard}")
    return shard


def plan_host_expert_tier(
    pack_kind: str,
    window: int,
    kv_format: str,
    kv_resident: int,
    elastic: bool,
    snapshot: HostSnapshot,
    prefer_resident: bool = True,
    commit_floor_mib: int = 3072,
    ram_floor_mib: int = 4096,
) -> dict:
    """Compute commit-safe AND elastic-safe host memory placement for 48GB DDR5 + Windows Commit Limit.

    Key hardware discoveries on 270K Plus + RTX 5060 8GB + 48GB DDR5 (3 GiB pagefile):
    - STQ 2.5bpw CPU expert complement is ~9.5 GiB total (100% fits in pinned RAM with >2.2 GiB commit free).
    - NVFP4 CPU expert complement is ~13.3 GiB total + swap places + ~2.5 GiB engine/CUDA/KV overhead.
      On Windows when commit_free < ~19 GiB OR when elastic=True with streaming KV, --mmap-experts
      gives 0 GiB expert commit, instant 5-6s loads, 9-12 GiB free commit, and guaranteed live
      POST /v1/vram lending (0 extra RAM needed on VRAM eviction), while Windows' 28 GiB Standby List
      caches the file pages in DDR5 at zero SSD read cost once warm!
    """
    # Empirically calibrated Windows Commit model on RTX 5060 8GB + 48GB DDR5:
    # - Basalt base process + CUDA + DFlash2 + checkpoints + caches commits ~10.3 GiB (NVFP4) / ~9.0 GiB (STQ)
    # - Pinned host backing store for streamed KV adds ~9 MiB/1K (NVFP4) or ~14 MiB/1K (INT8)
    # - Resident page-locked expert complement adds ~1.15x its GiB in Windows Commit (incl. swap places)
    kb_per_tok = 9 if kv_format == "nvfp4" else 14
    host_kv_mib = (window * kb_per_tok + 1023) // 1024 if kv_resident > 0 else 0
    base_commit_mib = (9200 if pack_kind == "stq" else 10400) + host_kv_mib
    elastic_evict_ram_mib = 3200 if elastic else 0

    # Extra headroom beyond base mmap commit available for page-locked resident experts
    usable_commit_mib = snapshot.commit_free_mib - commit_floor_mib - base_commit_mib
    usable_ram_mib = snapshot.avail_ram_mib - ram_floor_mib - (3200 + host_kv_mib) - elastic_evict_ram_mib
    safe_gib = int(min(usable_commit_mib / 1.18, usable_ram_mib) // 1024)

    full_need_gib = 10 if pack_kind == "stq" else 14

    if not prefer_resident:
        return {
            "mode": "mmap",
            "resident_budget_gib": 0,
            "host_kv_mib": host_kv_mib,
            "safe_gib": safe_gib,
            "reason": "zero-commit mmap (Standby DDR5 cached, full elastic VRAM lending)",
        }

    # STQ full complement is ~9.5 GiB (needs ~10.5 GiB extra commit over base? Actually total ~20.2 GiB commit)
    if pack_kind == "stq":
        stq_total_commit_need = 20200 + host_kv_mib + commit_floor_mib
        if snapshot.commit_free_mib >= stq_total_commit_need and usable_ram_mib >= 10240:
            return {
                "mode": "resident",
                "resident_budget_gib": 0,
                "host_kv_mib": host_kv_mib,
                "safe_gib": safe_gib,
                "reason": f"full pinned STQ complement (commit_free={snapshot.commit_free_mib}M >= {stq_total_commit_need}M)",
            }
        # Allow relaxed 1.5 GiB commit floor only if non-elastic 32K STQ
        if not elastic and host_kv_mib == 0 and snapshot.commit_free_mib >= 20200 + 1536 and usable_ram_mib >= 10240:
            return {
                "mode": "resident",
                "resident_budget_gib": 0,
                "host_kv_mib": host_kv_mib,
                "safe_gib": safe_gib,
                "reason": f"pinned STQ 32K (commit_free={snapshot.commit_free_mib}M)",
            }
        return {
            "mode": "mmap",
            "resident_budget_gib": 0,
            "host_kv_mib": host_kv_mib,
            "safe_gib": safe_gib,
            "reason": f"commit-safe mmap STQ (commit_free={snapshot.commit_free_mib}M < {stq_total_commit_need}M)",
        }

    # NVFP4: pinned resident needs >= 8 GiB safe extra commit & RAM; else commit-safe mmap
    if elastic and kv_resident > 0 and safe_gib < full_need_gib:
        return {
            "mode": "mmap",
            "resident_budget_gib": 0,
            "host_kv_mib": host_kv_mib,
            "safe_gib": safe_gib,
            "reason": f"commit-safe mmap for elastic streamed NVFP4 (safe_gib={safe_gib})",
        }

    if safe_gib >= full_need_gib:
        return {
            "mode": "resident",
            "resident_budget_gib": full_need_gib,
            "host_kv_mib": host_kv_mib,
            "safe_gib": safe_gib,
            "reason": f"full pinned NVFP4 resident (safe_gib={safe_gib})",
        }
    if safe_gib >= 8 and not elastic:
        return {
            "mode": "resident",
            "resident_budget_gib": safe_gib,
            "host_kv_mib": host_kv_mib,
            "safe_gib": safe_gib,
            "reason": f"commit-safe hybrid pinned NVFP4 ({safe_gib} GiB)",
        }
    return {
        "mode": "mmap",
        "resident_budget_gib": 0,
        "host_kv_mib": host_kv_mib,
        "safe_gib": safe_gib,
        "reason": f"commit-safe mmap NVFP4 (safe_gib={safe_gib}; preserves >= {commit_floor_mib} MiB commit)",
    }


def optimal_workers(pack_kind: str, logical_cpus: int = 24) -> tuple[int, str]:
    """270K Plus (8P+16E) measured optimal worker count per quantization regime.

    - STQ 2.5bpw: compute-bound trellis decoding -> 23 workers (all P+E except host loop) is +23-35% faster!
    - NVFP4: DDR5 bandwidth-bound (~88 GB/s) -> 18 workers saturates DDR5 while leaving 6 E-cores clean for OS/UI!
    """
    if pack_kind == "stq":
        return max(4, min(23, logical_cpus - 1)), "all"
    return max(4, min(18, logical_cpus - 6)), "all"


def basalt_env() -> dict[str, str]:
    paths = basalt_paths()
    env = os.environ.copy()
    env.update(
        PYTHONUTF8="1",
        PYTHONNOUSERSITE="1",
        PYTHONPATH=str(paths["deps"]),
        USERPROFILE=str(paths["runtime"].parent),
        PATH=str(paths["cuda_dir"]) + os.pathsep + env.get("PATH", ""),
    )
    return env
