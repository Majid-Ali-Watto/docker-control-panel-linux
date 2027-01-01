"""
Docker Operations Module
Core Docker command execution and basic operations.
"""

import os
import signal
import subprocess
from collections import deque

from src.utils.utils import async_run, apply_engine, sudo_command
from src.utils.threads import startThreadForTask


def run_docker_cmd(cmd, sudo=False, sudo_password=None, callback=None, loading_callback=None, cancellable=True):
    """Run docker command with optional sudo (see async_run for `cancellable`)"""
    async_run(cmd, callback, sudo=sudo, sudo_password=sudo_password, loading_callback=loading_callback,
              cancellable=cancellable)


def stream_docker_cmd(cmd, sudo=False, sudo_password=None, output_callback=None, complete_callback=None):
    """Run docker command asynchronously and stream combined stdout/stderr lines. `complete_callback`
    gets only the last lines: a followed log or event stream can run for days."""
    controller = {
        'process': None,
        'cancelled': False,
    }

    def task():
        cmd_ = apply_engine(cmd)
        use_sudo = bool(sudo and sudo_password)
        output_parts = deque(maxlen=200)
        return_code = -1
        try:
            process = subprocess.Popen(
                sudo_command(cmd_) if use_sudo else cmd_,
                shell=True,
                stdin=subprocess.PIPE if use_sudo else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            controller['process'] = process
            if controller['cancelled']:   # Cancel / window closed before the process existed
                _kill_group(process)

            if use_sudo and process.stdin:
                process.stdin.write(f"{sudo_password}\n")
                process.stdin.flush()
                process.stdin.close()

            if process.stdout:
                for line in iter(process.stdout.readline, ''):
                    output_parts.append(line)
                    if output_callback:
                        output_callback(line)
                process.stdout.close()

            return_code = process.wait()
        except (OSError, ValueError) as error:
            output_parts.append(f"\n{error}\n")
        if complete_callback:
            complete_callback(''.join(output_parts).strip(), return_code, controller['cancelled'])

    startThreadForTask(task)
    return controller


def _kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except Exception:
        try:
            process.terminate()
        except Exception:
            return False
    return True


def cancel_stream(controller):
    """Cancel a streaming command started by stream_docker_cmd. Before its process has started
    the request is remembered and the process is killed as soon as it exists."""
    if not controller:
        return False

    process = controller.get('process')
    if process is not None and process.poll() is not None:
        return False

    controller['cancelled'] = True
    if process is None:
        return True
    return _kill_group(process)


def show_table_command(cmd, columns, sudo=False, sudo_password=None, table_callback=None,
                      loading_callback=None, table_type=None, table_title=None, append=False):
    """Run docker command and show output in table"""
    def callback(result):
        rows = [line.split("\t") for line in result.splitlines() if line]
        if table_callback:
            table_callback(columns, rows, table_type, table_title, append)
    async_run(cmd, callback, sudo=sudo, sudo_password=sudo_password, loading_callback=loading_callback,
              report_errors=True)
