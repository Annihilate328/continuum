"""Desktop-only launcher behavior. No service or browser is started."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'desktop/live'))
import launch


class DesktopLaunchTests(unittest.TestCase):
    def run_mode(self, *args):
        with patch.object(sys, 'argv', ['launch.py', *args]):
            return launch.main()

    def test_default_checks_without_starting_service(self):
        with patch.object(launch, 'inspect_endpoint', return_value=('free', False)), \
             patch.object(launch, 'check') as check, \
             patch.object(launch.server, 'run_local') as serve:
            self.run_mode()
        check.assert_called_once_with()
        serve.assert_not_called()

    def test_desktop_starts_only_when_free(self):
        with patch.object(launch, 'inspect_endpoint', side_effect=[('free', False), ('same', True)]), \
             patch.object(launch, 'check'), patch.object(launch, 'start_background') as start:
            self.run_mode('--desktop')
        start.assert_called_once_with(None)

    def test_desktop_reuses_existing_service(self):
        with patch.object(launch, 'inspect_endpoint', return_value=('same', True)), \
             patch.object(launch, 'start_background') as start:
            self.run_mode('--desktop')
        start.assert_not_called()

    def test_internal_serve_does_not_open_a_browser(self):
        with patch.object(launch, 'inspect_endpoint', return_value=('free', False)), \
             patch.object(launch, 'check'), patch.object(launch.server, 'run_local') as serve:
            self.run_mode('--serve')
        serve.assert_called_once_with(isolated=False, port=18776)


if __name__ == '__main__':
    unittest.main()
