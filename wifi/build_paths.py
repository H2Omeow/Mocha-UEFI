"""Wi-Fi build destinations are independent of immutable R2b inputs."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEGACY = (ROOT / 'build/windows-avwifi-15035').resolve()
INPUT = LEGACY / 'wifi'
OUTPUT = Path(os.environ.get('MOCHA_WIFI_BUILD_ROOT', ROOT / 'build/windows-wifi-sdio-15035')).resolve()
if OUTPUT == LEGACY or LEGACY in OUTPUT.parents:
    raise ValueError('Choose a Wi-Fi build root outside the original R2b build')
