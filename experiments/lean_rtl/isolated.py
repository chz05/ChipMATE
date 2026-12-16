"""Run one generated program in a private scratch directory on Linux x86-64.

The caller supplies a fresh 0700 directory containing only inputs for this
session and trusted command arguments. No shell is used by the launcher.
Landlock ABI 1 protects file contents, not path metadata (e.g. stat).
Resource limits bound individual files and processes, not total disk usage.
"""
import math
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import threading

_lock = threading.Lock()
_build = None


def _launcher():
    global _build
    with _lock:
        if _build is None:
            directory = tempfile.TemporaryDirectory(prefix='isolated-')
            src = Path(__file__).with_name('isolated_exec.c').resolve()
            subprocess.run(['/usr/bin/gcc', '-std=c11', '-O2', '-Wall', '-Wextra',
                            '-Werror', str(src), '-o', directory.name + '/exec'],
                           check=True, env={'PATH': '/usr/bin:/bin', 'TMPDIR': directory.name})
            _build = directory
        return _build.name + '/exec'


def _runtime(command):
    name = Path(command[0]).name
    args = command[1:]
    if name == 'python3':
        # Use the distribution's standard library, excluding site-packages.
        binary = Path('/usr/bin/python3').resolve(strict=True)
        return name, ['r/usr/lib/' + binary.name], [str(binary), '-I', '-B', '-S', *args]
    if name == 'lean':
        binary = Path(command[0]).resolve(strict=True)
        if binary.name != 'lean' or binary.parent.name != 'bin':
            raise ValueError('Use the actual executable from elan which lean')
        return name, ['r' + str(binary.parents[1] / 'lib/lean')], [str(binary), '-j1', *args]
    if name in ('iverilog', 'vvp'):
        binary = Path(shutil.which(command[0]) or command[0]).resolve(strict=True)
        local = binary.parents[1] / 'icarus/usr/bin' / name
        if local.is_file():
            binary = local
        ivl = str(binary.parents[1] / 'lib/x86_64-linux-gnu/ivl')
        rules = ['r' + ivl]
        if name == 'iverilog':
            rules += ['x/bin/sh', 'x' + ivl + '/ivl', 'x' + ivl + '/ivlpp']
        return name, rules, [str(binary), '-B' if name == 'iverilog' else '-M', ivl, *args]
    raise ValueError('Unsupported runtime')


def run(command, *, cwd, timeout, input=None):
    """Return a byte-oriented CompletedProcess. Isolation failures raise."""
    if not (math.isfinite(timeout) and 0 < timeout <= 3600):
        raise ValueError('Invalid timeout')
    root = Path(cwd).resolve(strict=True)
    info = root.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700 or root in (Path.home(), Path.cwd())):
        raise ValueError('Use a fresh private temporary directory (mode 0700)')
    name, rules, argv = _runtime(list(map(os.fspath, command)))
    launch = [_launcher(), str(math.ceil(timeout) + 1), name, *rules, '--', *argv]
    env = dict.fromkeys(('HOME', 'TMPDIR', 'TMP', 'TEMP'), str(root))
    env.update(PATH='/usr/bin:/bin', LANG='C.UTF-8', LEAN_NUM_THREADS='1')
    # Unlinked ordinary files inherit the child's RLIMIT_FSIZE. A pipe drained
    # by communicate() could grow without bound before the wall-clock timeout.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with subprocess.Popen(launch, cwd=root, env=env, start_new_session=True,
                              stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                              stdout=out, stderr=err) as child:
            try:
                child.communicate(input, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise subprocess.TimeoutExpired(command, timeout) from exc
            finally:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(8 << 20), err.read(8 << 20)
    if child.returncode == 125 and stderr.startswith(b'isolation setup failed:'):
        raise RuntimeError(stderr.decode(errors='replace').strip())
    return subprocess.CompletedProcess(command, child.returncode, stdout, stderr)
