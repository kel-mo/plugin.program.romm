import unittest
from unittest import mock

import support  # noqa: F401
import xbmc
import xbmcgui

from resources.lib import kodi, plugin


class Search(unittest.TestCase):
    def find(self, term, shown=kodi.ADDON_ID, window=None):
        xbmcgui.ANSWERS['input'] = [term]
        del xbmc.BUILTINS[:]
        with mock.patch.object(xbmc, 'getInfoLabel', return_value=shown):
            plugin.find(window)
        return xbmc.BUILTINS

    def test_item_updates_the_window(self):
        self.assertEqual([b.split('(')[0] for b in self.find('mario')], ['Container.Update'])
        self.assertIn('search_term=mario', xbmc.BUILTINS[0])

    def test_favourite_opens_the_window(self):
        self.assertEqual([b.split('(')[0] for b in self.find('mario', '')], ['RunPlugin'])
        self.assertIn('window=games', xbmc.BUILTINS[0])
        self.assertEqual([b.split(',')[0] for b in self.find('mario', '', 'games')], ['ActivateWindow(games'])

    def test_cancel_does_nothing(self):
        self.assertEqual(self.find(''), [])

    def test_older_favourite_asks_in_a_new_script(self):
        del xbmc.BUILTINS[:]
        with mock.patch.object(plugin, 'end') as end, mock.patch.object(plugin.auth, 'check_paired_server'):
            plugin.dispatch('search', {})
        end.assert_called_once_with(False)
        self.assertEqual([b.split('(')[0] for b in xbmc.BUILTINS], ['RunPlugin'])
        self.assertIn('window=games', xbmc.BUILTINS[0])

    def test_menu_lists_search_as_an_item(self):
        added = {}
        with mock.patch.object(plugin.auth, 'is_paired', return_value=True), \
                mock.patch.object(plugin.xbmcplugin, 'addDirectoryItem', create=True,
                                  side_effect=lambda h, url, li, isFolder=False: added.update({url: isFolder})):
            plugin.root()
        self.assertEqual([folder for url, folder in added.items() if 'action=find' in url], [False])
        self.assertFalse([url for url in added if 'action=search' in url])


if __name__ == '__main__':
    unittest.main()
