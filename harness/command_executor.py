"""Docker-only generic shell executor. NO unsandboxed host fallback.

Permission checks happen in the runner BEFORE this executor is invoked.
Docker controls access to the filesystem; a permission approval is not a sandbox.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from .text_safety import safe_text
from .tools import ToolError


class CommandExecutionError(ValueError):
    pass


class SandboxInfrastructureError(CommandExecutionError, ToolError):
    """Docker could not start/configure the container (not an application exit)."""
    def __init__(self, message: str, code: str = "docker_unavailable"):
        super().__init__(message)
        self.code = code



class DockerCommandExecutor:
    def __init__(self, image: str | None = None, timeout: int = 30):
        self.image = image or os.environ.get('AGENT_SANDBOX_IMAGE', 'pure-agent-sandbox:v1')
        if not self.image or any(c.isspace() for c in self.image):
            raise CommandExecutionError('Geçersiz sandbox image adı')
        self.timeout = timeout

    def build_argv(self, workspace: Path, command: str, *, state_dir: Path | None = None) -> list[str]:
        if not isinstance(command, str) or not command.strip() or len(command) > 2000:
            raise CommandExecutionError('Boş veya çok uzun komut')
        root = workspace.resolve(strict=True)
        if not root.is_dir():
            raise CommandExecutionError('Workspace klasör değil')
        if root == Path('/') or root == Path.home().resolve():
            raise CommandExecutionError('Workspace olarak kök dizin veya ev dizininin tamamı kullanılamaz')
        # Only one workspace bind. No socket, host home, credentials or additional host paths.
        argv = [
            'docker', 'run', '--rm', '--init',
            '--network', 'none', '--read-only',
            '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--pids-limit', '128', '--memory', '512m', '--cpus', '1',
            '--user', f'{os.getuid()}:{os.getgid()}' if hasattr(os, 'getuid') else '65534:65534',
            '--workdir', '/workspace',
            '--mount', f'type=bind,src={root},dst=/workspace',
            '--tmpfs', '/tmp:rw,nosuid,noexec,size=64m',
            '--env', 'HOME=/tmp', '--env', 'PYTHONDONTWRITEBYTECODE=1',
        ]
        if state_dir is not None:
            state = state_dir.resolve()
            if state == root:
                raise CommandExecutionError('State directory cannot be the workspace root')
            if state.is_relative_to(root):
                relative = state.relative_to(root)
                # Hide runtime state behind a private in-container tmpfs mount.
                argv += ['--tmpfs', f'/workspace/{relative.as_posix()}:rw,nosuid,noexec,size=8m']
        argv += [self.image, 'timeout', str(self.timeout), 'sh', '-lc', command]
        return argv

    def run(self, workspace: Path, command: str, *, state_dir: Path | None = None) -> str:
        if not shutil.which('docker'):
            raise SandboxInfrastructureError('Docker bulunamadı. Host üzerinde çalıştırılmadı.', 'docker_missing')
        argv = self.build_argv(workspace, command, state_dir=state_dir)
        try:
            result = subprocess.run(
                argv, cwd=workspace.resolve(), capture_output=True,
                text=True, encoding='utf-8', errors='backslashreplace',
                timeout=self.timeout + 5, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxInfrastructureError('Docker başlatma/komut çalıştırma zaman aşımı', 'docker_timeout') from exc
        except OSError as exc:
            raise SandboxInfrastructureError(f'Docker başlatılamadı: {exc}', 'docker_launch') from exc
        # Exit 125 is reserved for Docker runtime failures. 126/127 can also
        # indicate failure to invoke the container command (but can occur in
        # an inner shell); classify 125 exclusively to avoid false positives.
        if result.returncode == 125:
            raw_error = safe_text(result.stderr[:1200])
            if 'invalid mount config' in raw_error or 'operation not permitted' in raw_error:
                code = 'mount_denied'
                hint = 'Docker Desktop File Sharing / macOS klasör izinlerini kontrol et.'
            elif 'Cannot connect to the Docker daemon' in raw_error or 'daemon' in raw_error.lower():
                code = 'daemon_unavailable'
                hint = 'Docker Desktop çalışıyor mu kontrol et.'
            elif 'Unable to find image' in raw_error or 'pull access denied' in raw_error:
                code = 'image_missing'
                hint = 'docker build -f Dockerfile.sandbox -t pure-agent-sandbox:v1 . çalıştır.'
            else:
                code = 'container_start_failed'
                hint = 'Docker yapılandırmasını ve image durumunu kontrol et.'
            raise SandboxInfrastructureError(f'{hint} Docker: {raw_error}', code)
        return json.dumps({
            'exit_code': result.returncode,
            'stdout': safe_text(result.stdout[:12000]),
            'stderr': safe_text(result.stderr[:12000]),
        }, ensure_ascii=True)
