"""Installation, health-check and removal entry points."""

import time as time

from .command import main as main
from .doctor import doctor as doctor
from .uninstall import uninstall_main as uninstall_main
