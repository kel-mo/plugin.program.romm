import os
import unittest
from unittest import mock

import support

from resources.lib import cores, kodi

TOPOLOGY = {
    'game.libretro.cemu': '<logicaltopology><port type="controller" id="1">'
                          '<accepts controller="game.controller.wiiu.gamepad"/>'
                          '<accepts controller="game.controller.wiiu.pro"/></port>'
                          '<port type="controller" id="2"><accepts controller="game.controller.wiimote"/></port>'
                          '</logicaltopology>',
    'game.libretro.nestopia': '<logicaltopology><port id="1"><accepts controller="game.controller.nes"/>'
                              '</port></logicaltopology>',
    'game.libretro.beetle-psx': '<logicaltopology><port type="keyboard" id="0"/>'
                                '<port type="controller" id="1">'
                                '<accepts controller="game.controller.ps.gamepad"/>'
                                '<accepts controller="game.controller.ps.dualshock"/></port></logicaltopology>',
}
IMPORTS = '<addon id="{}"><requires><import addon="game.controller.ps.gamepad"/></requires></addon>'


class Controllers(unittest.TestCase):
    def setUp(self):
        self.dir = support.scratch('controllers')
        for core_id, xml in TOPOLOGY.items():
            os.makedirs(os.path.join(self.dir, core_id, 'resources'))
            with open(os.path.join(self.dir, core_id, 'resources', 'topology.xml'), 'w') as f:
                f.write(xml)
        self.have = {'game.controller.default', 'game.controller.snes'}
        self.repo = {'game.controller.wiiu.gamepad', 'game.controller.wiiu.pro', 'game.controller.wiimote',
                     'game.controller.ps.gamepad', 'game.controller.ps.dualshock', 'game.controller.nes'}
        self.declined = set()
        self.calls = []
        for target, name, fake in ((cores.kodi, 'jsonrpc', self.rpc), (cores.xbmc, 'executebuiltin', self.builtin)):
            patcher = mock.patch.object(target, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        if os.path.exists(cores.DECLINED_CONTROLLERS_FILE):
            os.remove(cores.DECLINED_CONTROLLERS_FILE)

    def rpc(self, method, **params):
        if method == 'Addons.GetAddons':
            ids = self.have if params.get('installed') else self.repo - self.have
            return {'addons': [{'addonid': a} for a in sorted(ids)]}
        if method == 'Addons.GetAddonDetails':
            return {'addon': {'addonid': params['addonid'], 'path': os.path.join(self.dir, params['addonid'])}}
        return None

    def builtin(self, command, wait=False):
        self.calls.append(command)
        addon_id = command[len('InstallAddon('):-1]
        if addon_id not in self.declined:
            self.have.add(addon_id)

    def test_first_controller_port_is_read_in_order(self):
        self.assertEqual(cores.first_port_controllers('game.libretro.beetle-psx'),
                         ['game.controller.ps.gamepad', 'game.controller.ps.dualshock'])

    def test_a_port_with_no_type_is_a_controller_port(self):
        self.assertEqual(cores.first_port_controllers('game.libretro.nestopia'), ['game.controller.nes'])

    def test_resetting_emulator_choices_forgets_declined_profiles(self):
        self.declined.add('game.controller.wiiu.gamepad')
        cores.install_controllers(['game.libretro.cemu'])
        cores.reset_user_choices()
        self.declined.clear()
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.wiiu.gamepad)'] * 2)

    def test_kodi_offers_the_profiles_a_core_imports(self):
        with open(os.path.join(self.dir, 'game.libretro.beetle-psx', 'addon.xml'), 'w') as f:
            f.write(IMPORTS.format('game.libretro.beetle-psx'))
        cores.install_controllers(['game.libretro.beetle-psx'])
        self.assertEqual(self.calls, [])

    def test_an_optional_import_is_still_offered(self):
        with open(os.path.join(self.dir, 'game.libretro.beetle-psx', 'addon.xml'), 'w') as f:
            f.write(IMPORTS.format('game.libretro.beetle-psx').replace('gamepad"', 'gamepad" optional="true"'))
        cores.install_controllers(['game.libretro.beetle-psx'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.ps.gamepad)'])

    def test_a_core_without_topology_needs_nothing(self):
        cores.install_controllers(['game.libretro.mgba'])
        self.assertEqual(self.calls, [])

    def test_one_prompt_for_the_first_accepted_profile(self):
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.wiiu.gamepad)'])
        self.assertIn('game.controller.wiiu.gamepad', self.have)

    def test_nothing_is_asked_when_the_port_has_a_profile(self):
        self.have.add('game.controller.wiiu.pro')
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, [])

    def test_a_declined_profile_is_not_asked_again(self):
        self.declined.add('game.controller.wiiu.gamepad')
        cores.install_controllers(['game.libretro.cemu'])
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.wiiu.gamepad)'])
        self.assertEqual(kodi.read_json(cores.DECLINED_CONTROLLERS_FILE), ['game.controller.wiiu.gamepad'])

    def test_the_first_profile_a_repository_has_is_offered(self):
        self.repo.discard('game.controller.wiiu.gamepad')
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.wiiu.pro)'])

    def test_nothing_is_offered_or_remembered_without_a_repository(self):
        self.repo.clear()
        cores.install_controllers(['game.libretro.cemu'])
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(cores.DECLINED_CONTROLLERS_FILE))

    def test_each_candidate_core_gets_its_own_profile(self):
        cores.install_controllers(['game.libretro.beetle-psx', 'game.libretro.cemu'])
        self.assertEqual(self.calls, ['InstallAddon(game.controller.ps.gamepad)',
                                      'InstallAddon(game.controller.wiiu.gamepad)'])


if __name__ == '__main__':
    unittest.main()
