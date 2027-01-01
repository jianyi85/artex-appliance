"""Docker Compose invocation helpers for the appliance stack."""
from __future__ import annotations

from . import config as cfgmod
from .util import run

PROJECT_NAME = "artex-appliance"


def compose_cmd():
    return [
        "docker",
        "compose",
        "-p",
        PROJECT_NAME,
        "--project-directory",
        str(cfgmod.state_dir()),
        "-f",
        str(cfgmod.compose_file()),
        "-f",
        str(cfgmod.overlay_file()),
        "--env-file",
        str(cfgmod.env_file()),
    ]


def compose(*args, check=False, timeout=None, env=None):
    return run(compose_cmd() + list(args), check=check, timeout=timeout, env=env)


def compose_text(*args, timeout=None):
    p = compose(*args, timeout=timeout)
    return (p.stdout or "") + (p.stderr or "")


def stack_up(pull="never"):
    args = ["up", "-d"]
    if pull:
        args += ["--pull", pull]
    return compose(*args)


def stack_down():
    return compose("down", "--remove-orphans")


def stack_ps():
    return compose("ps", "-a")
