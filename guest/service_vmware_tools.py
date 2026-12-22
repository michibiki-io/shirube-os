#!/usr/bin/python3
"""Apply the VMware Tools policy at boot and on a configuration commit."""
from pathlib import Path
import subprocess
import sys

from vyos import ConfigError
from vyos.config import Config
from vyos.configtree import ConfigTree


CONFIG_PATH = ['service', 'vmware-tools', 'disable']
RUNTIME = Path('/run/shirube-vmware-tools')
SERVICE = 'open-vm-tools.service'
AUTH_SERVICE = 'vgauth.service'


def get_config(config=None):
    if config is None:
        config = Config()
    return config.exists(CONFIG_PATH)


def verify(disabled):
    pass


def generate(disabled):
    pass


def apply(disabled, *, boot=False):
    ready = RUNTIME / 'ready'
    if not boot and not ready.exists():
        # A boot-config commit can invoke the handler before the entire
        # configuration has been applied. The boot loader reconciles it then.
        return

    RUNTIME.mkdir(mode=0o755, exist_ok=True)
    blocked = RUNTIME / 'disabled'
    previously_disabled = blocked.exists()
    if disabled:
        blocked.touch()
    else:
        blocked.unlink(missing_ok=True)

    if boot:
        ready.touch()
        if disabled:
            return

    # The native VMware conditions on both units also apply to explicit starts.
    action = ['stop', SERVICE, AUTH_SERVICE] if disabled else ['start', SERVICE]
    try:
        subprocess.run(['systemctl', *action], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        if not boot:
            if previously_disabled:
                blocked.touch()
            else:
                blocked.unlink(missing_ok=True)
        raise ConfigError(f'Could not {action[0]} VMware Tools: {error}') from None


if __name__ == '__main__':
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--boot':
            config = ConfigTree(Path(sys.argv[2]).read_text())
            apply(get_config(config), boot=True)
        else:
            apply(get_config())
    except (ConfigError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
