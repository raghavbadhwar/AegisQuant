"""Shell-free runner for the repository's verified Linux network deny filter."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
repo, archive, suite, runner = map(Path, sys.argv[1:])
release = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
subprocess.run(['git','-C',str(repo),'diff','--exit-code','HEAD','--','aegis','apps'],check=True)
sys.path.insert(0, str(repo / 'tools' / 'software-factory'))
from isolation import network_filter
with tempfile.TemporaryFile() as descriptor:
    fd = descriptor.fileno()
    network_filter(descriptor)
    subprocess.run(['bwrap', '--die-with-parent', '--unshare-net', '--ro-bind', '/', '/',
        '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
        '--clearenv', '--setenv', 'PATH', '/usr/bin:/bin',
        '--seccomp', str(fd), '--chdir', str(repo), '--',
        sys.executable, '-I', '-B', str(runner), str(repo), str(archive), str(suite), release],
        pass_fds=(fd,), check=True)
