# -*- coding: utf-8 -*-
"""Prepare a ROM locally and hand it to RetroPlayer."""
import contextlib
import datetime
import os
import time
import traceback

import xbmc
import xbmcgui
import xbmcplugin

from . import auth, bios, cache, cores, kodi
from .api import ApiError, AuthError, RommClient

ARCHIVE_ADDON = 'vfs.libarchive'
STARTING = 'starting'                    # kodi.state: a game is being fetched to play
FETCHING = 'fetching'                    # kodi.state: the favourites download is at work on a game
WAIT = 120


def _human(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return '{:.0f} {}'.format(n, unit) if unit == 'B' else '{:.1f} {}'.format(n, unit)
        n /= 1024
    return '{:.1f} TB'.format(n)


def release_date(rom):
    """RomM metadatum first_release_date is epoch milliseconds."""
    ms = (rom.get('metadatum') or {}).get('first_release_date')
    if not ms:
        return None
    try:
        return datetime.datetime.fromtimestamp(int(ms) / 1000, datetime.timezone.utc).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class Progress:
    def __init__(self, title):
        self.dialog = xbmcgui.DialogProgress()
        self.dialog.create(title)

    def files(self, done, total, index, count, name):
        if self.dialog.iscanceled():
            return False
        pct = min(100, int(done * 100 / total)) if total else 0
        line = '{}[CR]{}'.format(name, kodi.L(30609, _human(done), _human(total)) if total else _human(done))
        if count > 1:
            line = '{}/{}  {}'.format(index, count, line)
        self.dialog.update(pct, line)
        return True

    def bios(self, index, count, name):
        self.dialog.update(0, '{}: {} ({}/{})'.format(kodi.L(30613), name, index, count))

    def text(self, msg):
        self.dialog.update(0, msg)

    def close(self):
        self.dialog.close()


def fill_game_tag(li, rom, game_client=None):
    tag = li.getGameInfoTag()
    tag.setTitle(rom.get('name') or rom.get('fs_name_no_tags') or rom.get('fs_name') or '')
    tag.setPlatform(rom.get('platform_display_name') or rom.get('platform_slug') or '')
    meta = rom.get('metadatum') or {}
    if meta.get('genres'):
        tag.setGenres([str(g) for g in meta['genres']])
    if meta.get('companies'):
        tag.setDeveloper(', '.join(str(c) for c in meta['companies'][:3]))
    if rom.get('summary'):
        tag.setOverview(rom['summary'])
    released = release_date(rom)
    if released:
        tag.setYear(released.year)
    if game_client:
        tag.setGameClient(game_client)
    return tag


def choose(files, candidates, exts, pin, choice=None, autodetect=False):
    """(core to pin or None, launch file). A pinned core must list the launch file's extension."""
    if autodetect and candidates:                       # the core finds the game from the file's folder
        return candidates[0], cache.pick_launch_file(files, exts)
    if not (pin and candidates):
        return None, cache.pick_launch_file(files, exts)
    for core in candidates:
        own = cores.core_extensions(core)
        if own is None:                                 # list unknown: trust the platform's, as before
            return core, cache.pick_launch_file(files, exts)
        core_exts = own & exts if exts else own         # narrows the platform's, never widens
        path = cache.pick_launch_file(files, core_exts) if core_exts else None
        if path and _ext(path) in core_exts:
            return core, path
        if core == choice:                              # never swap the user's own pick for another
            shown = _ext(path or cache.pick_launch_file(files, exts) or '')
            raise ApiError(kodi.L(30640, cores.core_label(core), shown.upper() or '?'))
    return None, cache.pick_launch_file(files, exts)


def _ext(path):
    return os.path.splitext(path)[1].lstrip('.').lower()


def pin_wanted(want_play, candidates, choice):
    # a user's explicit per-platform choice always pins
    return bool(want_play and candidates and (kodi.setting_bool('pin_core') or choice == candidates[0]))


def remember(rom_id, launch_path, pinned, candidates):
    """Note the file and core going to RetroPlayer, and whether that game's files will hold progress."""
    cache.remember_launch(rom_id, launch_path, cache.keeps_progress(launch_path, [pinned] if pinned else candidates),
                          pinned)


def ask_sync():
    """Once, as BIOS files and saves go outside RomM's own folder: no turns both off."""
    if kodi.setting_bool('sync_asked'):
        return
    on = kodi.setting_bool('sync_bios') or kodi.setting_bool('sync_saves')
    if on and not xbmcgui.Dialog().yesno(kodi.ADDON_NAME, kodi.L(30725)):
        kodi.set_setting_bool('sync_bios', False)
        kodi.set_setting_bool('sync_saves', False)
    kodi.set_setting_bool('sync_asked', True)


def _archive_addon_enabled():
    """True or False, or None when it isn't installed."""
    details = kodi.jsonrpc('Addons.GetAddonDetails', addonid=ARCHIVE_ADDON, properties=['enabled']) or {}
    return (details.get('addon') or {}).get('enabled')


def can_unpack(rom):
    """Before the download: Kodi's own install (or enable) prompt for the add-on a .7z needs."""
    if not cache.needs_archive_addon(rom, cores.extensions(cores.rom_platform(rom))):
        return True
    enabled = _archive_addon_enabled()
    if enabled:
        return True
    builtin = 'InstallAddon' if enabled is None else 'EnableAddon'
    xbmc.executebuiltin('{}({})'.format(builtin, ARCHIVE_ADDON), True)
    if _archive_addon_enabled():
        return True
    xbmcgui.Dialog().ok(rom.get('name') or kodi.ADDON_NAME, kodi.L(30646))
    return False


@contextlib.contextmanager
def going_first():
    """Pauses the favourites download, which may be on the same file."""
    kodi.set_state(STARTING, '1')
    try:
        monitor = xbmc.Monitor()
        end = time.time() + WAIT
        while kodi.state(FETCHING) and time.time() < end and not monitor.waitForAbort(0.1):
            pass
        kodi.set_state(FETCHING)                         # after WAIT it was left by a script that died
        yield
    finally:
        kodi.set_state(STARTING)


def prepare(rom, client, progress, want_play=True):
    """Download, extract, mirror BIOS. Returns (launch_path, game_client or None)."""
    slug = cores.rom_platform(rom)
    installed = cores.installed_clients()
    candidates = cores.candidates(slug, installed)
    if want_play and not candidates:
        return None, None

    _dir, files = cache.ensure_rom(rom, client, progress.files)
    exts = cores.extensions(slug)
    files = cache.extract_if_needed(files, exts, progress.files, cores.keeps_archives(slug))
    choice = cores.user_choices().get(cores.canonical_slug(slug))
    pinned, launch_path = choose(files, candidates, exts, pin_wanted(want_play, candidates, choice), choice,
                                 cores.autodetects(slug))
    if not launch_path:
        raise ApiError(kodi.L(30623))
    if want_play:
        remember(rom['id'], launch_path, pinned, candidates)

    if want_play and kodi.setting_bool('sync_saves'):
        _pull_saves(rom, client, progress, launch_path, installed)

    if candidates and kodi.setting_bool('sync_bios'):
        try:
            bios.mirror(client, {'id': rom['platform_id'], 'slug': slug}, candidates, progress.bios)
        except (ApiError, OSError, ValueError) as e:
            kodi.log('BIOS mirror failed: {}'.format(e))
    cache.evict(keep_rom_id=rom['id'])
    return launch_path, pinned


def _pull_saves(rom, client, progress, launch_path, installed):
    try:
        from . import device, saves
        saves.sync_rom(client, rom, device.ensure_device(client), 'pull', progress=progress.text,
                       launch_path=launch_path, installed=installed)
    except Exception as e:  # never block a launch on save sync
        kodi.log('save sync before launch failed: {}'.format(e))


def resolve(handle, rom_id):
    client = RommClient()
    progress = None
    try:
        auth.check_paired_server(client)
        rom = client.rom(rom_id)
        slug = cores.rom_platform(rom)
        # before Progress: Kodi's install job closes the progress dialog
        if not cores.candidates(slug) and not cores.offer_install(slug, rom.get('platform_display_name') or slug):
            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            return
        if not can_unpack(rom):
            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            return
        ask_sync()
        progress = Progress(kodi.L(30608, rom.get('name') or ''))
        with going_first():
            launch_path, game_client = prepare(rom, client, progress)
        progress.close()
        progress = None
        if not launch_path:
            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
            return
        cores.install_controllers([game_client] if game_client else cores.candidates(slug))
        li = xbmcgui.ListItem(rom.get('name') or os.path.basename(launch_path), path=launch_path, offscreen=True)
        fill_game_tag(li, rom, game_client=game_client)
        if rom.get('path_cover_large'):
            li.setArt({'thumb': client.asset_url(rom['path_cover_large'])})
        kodi.log('launching {} with {}'.format(launch_path, game_client or 'Kodi default'))
        # needs Kodi with RetroPlayer playing the resolved (dyn) path (xbmc#29393)
        xbmcplugin.setResolvedUrl(handle, True, li)
    except AuthError as e:
        _fail(handle, progress, str(e))
    except ApiError as e:
        if str(e) != 'cancelled':
            kodi.log('play failed: {}'.format(e))
            _fail(handle, progress, str(e), kodi.L(30610))
        else:
            _fail(handle, progress, None)
    except Exception as e:  # disk, archive or unexpected server data; never leave Kodi waiting
        kodi.log(traceback.format_exc())
        _fail(handle, progress, str(e), kodi.L(30610))


def download_only(rom_id):
    client = RommClient()
    progress = None
    try:
        auth.check_paired_server(client)
        rom = client.rom(rom_id)
        if not can_unpack(rom):
            return
        ask_sync()
        progress = Progress(kodi.L(30608, rom.get('name') or ''))
        with going_first():
            prepare(rom, client, progress, want_play=False)
        progress.close()
        kodi.notify(kodi.L(30624), rom.get('name'))
    except Exception as e:
        if progress:
            progress.close()
        if str(e) != 'cancelled':
            kodi.log(traceback.format_exc())
            kodi.error(str(e), kodi.L(30610))


def _fail(handle, progress, message, heading=None):
    if progress:
        progress.close()
    if message:
        kodi.error(message, heading)
    xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
