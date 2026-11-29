"""Keep a read-only ZArchive mounted while the launcher or game uses its files."""
import contextlib
import ctypes
import os
import subprocess
import time
import uuid


@contextlib.contextmanager
def mounted_archive(archive, workspace, tools):
    import win32api
    import win32con
    import win32job

    helper = tools / "SimpleXisoDrive.exe"
    if not helper.is_file():
        raise ValueError("ZArchive support needs tools\\SimpleXisoDrive.exe. See START.txt.")
    try:
        dokan = ctypes.WinDLL("dokan2.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    except OSError as error:
        raise ValueError("ZArchive support needs the Windows x64 Dokan 2 driver. See START.txt.") from error
    dokan.DokanRemoveMountPoint.argtypes = [ctypes.c_wchar_p]
    mount = workspace / "archive-view"
    mounted_target = workspace / "archive-volume.txt"
    if mount.is_junction() and mounted_target.is_file() and os.readlink(mount) == mounted_target.read_text():
        try:
            mount.stat()
        except OSError as error:
            if error.winerror not in (2, 3, 433):
                raise
            mount.rmdir()  # A previous launcher died and its Dokan volume is gone.
    mount.mkdir(exist_ok=True)
    if mount.is_junction() or mount.is_symlink() or any(mount.iterdir()):
        raise ValueError(f"The archive mount folder is already in use: {mount}")
    # Keep the directory spelling stable across mounts. Dokan assigns a fresh
    # volume GUID each time, so resolving this path would break saved file links.
    log_path = workspace / "archive.log"
    job_handle = win32job.CreateJobObject(None, uuid.uuid4().hex)
    with contextlib.closing(job_handle) as job, log_path.open("w", encoding="utf-8") as log:
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        process = subprocess.Popen([helper, archive, mount], cwd=workspace, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
            with contextlib.closing(win32api.OpenProcess(access, False, process.pid)) as handle:
                win32job.AssignProcessToJobObject(job, handle)
            deadline = time.monotonic() + 60
            while not mount.is_junction():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise ValueError(f"Could not mount {archive.name}. Check Dokan, .NET 10 and {log_path}.")
                time.sleep(.1)
            mounted_target.write_text(os.readlink(mount))
            for root in (mount, mount / "app0"):
                if (root / "eboot.bin").is_file() and (root / "sce_sys/param.json").is_file():
                    yield root
                    return
            raise ValueError("The archive must contain eboot.bin and sce_sys at its root or under app0.")
        finally:
            if process.poll() is None:
                if mount.is_junction():
                    dokan.DokanInit()
                    try:
                        dokan.DokanRemoveMountPoint(str(mount))
                    finally:
                        dokan.DokanShutdown()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait()
            # Dokan may leave a directory junction pointing to the dismounted
            # volume. RemoveDirectory removes only the mount point itself.
            mount.rmdir()
            mounted_target.unlink(missing_ok=True)
