"""Keep a read-only ZArchive mounted while the launcher or game uses its files."""
import contextlib
import ctypes
import os
import subprocess
import sys
import time
import uuid


def directory_id(path):
    entry = path.lstat()
    return f"directory {entry.st_dev}:{entry.st_ino}"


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
    if (mount.is_junction() and mounted_target.is_file()
            and mounted_target.read_text() in (directory_id(mount), os.readlink(mount))):
        # After a crash Windows can still be tearing down the previous job.
        deadline = time.monotonic() + 3
        while mount.is_junction():
            try:
                mount.stat()
            except OSError as error:
                if error.winerror in (2, 3, 433):
                    mount.rmdir()  # Remove the dead junction itself.
                    break
                if error.winerror != 995:
                    raise
            if time.monotonic() >= deadline:
                raise ValueError(f"The archive mount folder is already in use: {mount}")
            time.sleep(.1)
    mount.mkdir(exist_ok=True)
    if mount.is_junction() or mount.is_symlink() or any(mount.iterdir()):
        raise ValueError(f"The archive mount folder is already in use: {mount}")
    # Dokan turns this directory into a mount point without changing its NTFS
    # file ID. Record ownership before the helper can create a junction.
    mounted_target.write_text(directory_id(mount))
    # Keep the directory spelling stable across mounts. Dokan assigns a fresh
    # volume GUID each time, so resolving this path would break saved file links.
    log_path = workspace / "archive.log"
    job_handle = win32job.CreateJobObject(None, uuid.uuid4().hex)
    with contextlib.closing(job_handle) as job, log_path.open("w", encoding="utf-8") as log:
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        process = subprocess.Popen([sys.executable, "-I", "-B", __file__, helper, archive, mount],
                                   cwd=workspace, stdin=subprocess.PIPE,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
            with contextlib.closing(win32api.OpenProcess(access, False, process.pid)) as handle:
                win32job.AssignProcessToJobObject(job, handle)
            # The worker can start Dokan only after it belongs to the job.
            process.stdin.write(b"1")
            process.stdin.close()
            deadline = time.monotonic() + 60
            while not mount.is_junction():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise ValueError(f"Could not mount {archive.name}. Check Dokan, .NET 10 and {log_path}.")
                time.sleep(.1)
            for root in (mount, mount / "app0"):
                if (root / "eboot.bin").is_file() and (root / "sce_sys/param.json").is_file():
                    yield root
                    return
            raise ValueError("The archive must contain eboot.bin and sce_sys at its root or under app0.")
        finally:
            process.stdin.close()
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
                    win32job.TerminateJobObject(job, 1)
                    process.wait()
            # Dokan may leave a directory junction pointing to the dismounted
            # volume. RemoveDirectory removes only the mount point itself.
            with contextlib.suppress(FileNotFoundError):
                mount.rmdir()
            mounted_target.unlink(missing_ok=True)


if __name__ == "__main__":
    # EOF means the launcher exited before assigning us to its kill-on-close job.
    if sys.stdin.buffer.read(1) != b"1":
        sys.exit(1)
    sys.exit(subprocess.run(sys.argv[1:], stdin=subprocess.DEVNULL).returncode)
