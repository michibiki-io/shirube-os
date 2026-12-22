"""VMware Tools configuration lifecycle and startup policy."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VMwareToolsTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        with patch.dict(sys.modules, {
            'vyos': SimpleNamespace(ConfigError=type('ConfigError', (Exception,), {})),
            'vyos.config': SimpleNamespace(Config=Mock()),
            'vyos.configtree': SimpleNamespace(ConfigTree=Mock()),
        }):
            self.tools = load_module('vmware_tools', 'guest/service_vmware_tools.py')
        self.tools.RUNTIME = self.work / 'run'
        with patch.object(sys, 'path', sys.path.copy()):
            self.image = load_module('vmware_tools_image', 'containers/native/image.py')

    def test_installation_gates_both_units_and_disables_network_power_scripts(self):
        config = ROOT / 'guest/vmware-tools.conf'
        self.image.install_vmware_tools_policy(self.work, config)
        for unit in (self.tools.SERVICE, self.tools.AUTH_SERVICE):
            with self.subTest(unit=unit):
                dropin = self.work / 'etc/systemd/system' / f'{unit}.d' / 'shirube-config.conf'
                self.assertIn('ConditionVirtualization=vmware', dropin.read_text())
                self.assertIn('ConditionPathExists=/run/shirube-vmware-tools/ready', dropin.read_text())
                self.assertIn('ConditionPathExists=!/run/shirube-vmware-tools/disabled', dropin.read_text())
        service = self.work / 'etc/systemd/system/open-vm-tools.service.d/shirube-config.conf'
        self.assertIn('Requires=vgauth.service', service.read_text())
        self.assertIn('ExecStart=/usr/bin/vmtoolsd --config /etc/shirube/vmware-tools.conf',
                      service.read_text())
        self.assertEqual((self.work / 'etc/shirube/vmware-tools.conf').read_text(), config.read_text())
        self.assertIn('suspend-script=\nresume-script=\n', config.read_text())

    def test_boot_load_and_config_commit(self):
        ready = self.tools.RUNTIME / 'ready'
        disabled = self.tools.RUNTIME / 'disabled'
        with patch.object(self.tools.subprocess, 'run') as run:
            self.tools.apply(True)
            self.tools.apply(False)
            run.assert_not_called()
            self.assertFalse(ready.exists())

            self.tools.apply(True, boot=True)
            run.assert_not_called()
            self.assertTrue(ready.exists())
            self.assertTrue(disabled.exists())

            self.tools.apply(False)
            run.assert_called_once_with(['systemctl', 'start', self.tools.SERVICE], check=True)
            self.assertFalse(disabled.exists())

            self.tools.apply(True)
            run.assert_called_with(
                ['systemctl', 'stop', self.tools.SERVICE, self.tools.AUTH_SERVICE], check=True)
            self.assertTrue(disabled.exists())

    def test_fresh_boot_uses_default_when_config_omits_vmware_tools(self):
        config = Mock()
        config.exists.return_value = False
        with patch.object(self.tools.subprocess, 'run') as run:
            self.tools.apply(self.tools.get_config(config), boot=True)
        config.exists.assert_called_once_with(['service', 'vmware-tools', 'disable'])
        self.assertFalse((self.tools.RUNTIME / 'disabled').exists())
        run.assert_called_once_with(['systemctl', 'start', self.tools.SERVICE], check=True)

    def test_failed_config_change_restores_previous_gate(self):
        self.tools.apply(True, boot=True)
        with patch.object(self.tools.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'systemctl')):
            with self.assertRaises(self.tools.ConfigError):
                self.tools.apply(False)
        self.assertTrue((self.tools.RUNTIME / 'disabled').exists())

    def test_xml_exposes_disable_in_the_config_handler(self):
        template = ElementTree.parse(ROOT / 'guest/service_vmware_tools.xml')
        node = template.find(".//node[@name='vmware-tools']")
        self.assertEqual(node.get('owner'), '/usr/libexec/vyos/conf_mode/service_vmware_tools.py')
        self.assertIsNotNone(node.find("./children/leafNode[@name='disable']/properties/valueless"))

    def test_boot_loader_does_not_invoke_the_handler_after_a_failed_commit(self):
        loader = self.work / 'loader.py'
        loader.write_text(
            'def load():\n'
            '    try:\n'
            '        commit()\n'
            '    except ValueError:\n'
            '        return 1\n'
            '    time_elapsed_load = time_end_load - time_begin_load\n'
        )
        self.image.configure_vmware_boot(loader)
        command = Mock()
        commit = Mock()
        environment = {
            'cmd': command, 'commit': commit, 'file_name': '/config/config.boot',
            'time_end_load': 1, 'time_begin_load': 0,
        }
        exec(compile(loader.read_text(), str(loader), 'exec'), environment)
        commit.side_effect = ValueError
        self.assertEqual(environment['load'](), 1)
        command.assert_not_called()
        commit.side_effect = None
        environment['load']()
        command.assert_called_once_with([
            '/usr/libexec/vyos/conf_mode/service_vmware_tools.py', '--boot', '/config/config.boot',
        ])
