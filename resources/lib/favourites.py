# -*- coding: utf-8 -*-
"""Download every favourite in the background, so each one starts at once."""
import time
import traceback

import xbmc
import xbmcgui

from . import cache, cores, kodi, launch, props
from .api import ApiError, AuthError

PAGE = 250
NAMED = 5
QUIET = 15                               # seconds after a game before going on: the next may still be starting
RUNNING = 'favourites'                   # kodi.state: the download that runs now


class Progress:
    """One small bar over all the games. It has no Cancel button: clearing RUNNING stops it."""

    def __init__(self, total, token):
        self.dialog = xbmcgui.DialogProgressBG()
        self.dialog.create(kodi.L(30038))
        self.total = total or 1
        self.before = self.size = self.pct = 0
        self.token = token

    def stopped(self):
        return kodi.state(RUNNING) != self.token

    def game(self, index, count, name, size):
        self.before += self.size
        self.size = size
        self.name = name
        self.heading = '{} {}/{}'.format(kodi.L(30038), index, count)
        self.text(name)

    def files(self, done, total, index, count, name):
        if self.stopped() or _playing():
            return False
        part = (index - 1 + (min(1, done / total) if total else 0)) / count
        # unpacking counts from 0 again: the bar waits
        self.pct = max(self.pct, min(100, int((self.before + part * self.size) * 100 / self.total)))
        self.text(self.name)
        return True

    def bios(self, index, count, name):
        pass

    def text(self, msg):
        self.dialog.update(self.pct, self.heading, msg)

    def close(self):
        self.dialog.close()


def _playing():
    return bool(kodi.state(launch.STARTING)) or xbmc.getCondVisibility('Player.HasGame')


def _size(rom):
    return rom.get('fs_size_bytes') or 0


def _names(roms):
    names = [r.get('name') or r.get('fs_name') or str(r['id']) for r in roms]
    return ', '.join(names[:NAMED] + ['…'] * (len(names) > NAMED))


def _packed(rom):
    return cache.needs_archive_addon(rom, cores.extensions(cores.rom_platform(rom)))


def _wanted(client):
    """(favourites not downloaded yet, smallest first; those Kodi has no emulator for)"""
    roms, total = [], 1
    while len(roms) < total:
        page, total = client.roms(offset=len(roms), limit=PAGE, favorite='true')
        if not page:
            break
        roms += page
    props.favourite_ids(client)                          # for what evict() removes last
    installed, available, choices = cores.installed_clients(), cores.available_clients(), cores.user_choices()
    wanted, unplayable = [], []
    for rom in roms:
        slug = cores.rom_platform(rom)
        if not (cores.is_supported(slug, installed, choices) or cores.installable(slug, available, choices)):
            unplayable.append(rom)
        elif not cache.is_current(rom) or _packed(rom):
            wanted.append(rom)
    return sorted(wanted, key=_size), unplayable


def _fitting(roms):
    room, fitting = cache.spare(), []
    for rom in roms:
        room -= _size(rom)
        if room < 0:
            break
        fitting.append(rom)
    return fitting


def _choose(roms, unplayable):
    """Ask once about the whole lot; the games to download now."""
    note = '[CR]' + kodi.L(30653, _names(unplayable)) if unplayable else ''
    size = launch._human(sum(map(_size, roms)))
    fitting = _fitting(roms)
    if not roms and not note:
        kodi.notify(kodi.L(30647))
    elif not fitting:
        text = kodi.L(30650, len(roms), size, launch._human(max(0, cache.spare()))) if roms else kodi.L(30647)
        xbmcgui.Dialog().ok(kodi.L(30038), text + note)
    else:
        text = (kodi.L(30648, len(roms), size) if len(fitting) == len(roms)
                else kodi.L(30649, len(roms), size, len(fitting)))
        if xbmcgui.Dialog().yesno(kodi.L(30038), text + note):
            return fitting
    return []


def _wait(progress):
    """Until no game is starting or running. False when the download should end."""
    monitor = xbmc.Monitor()
    quiet = QUIET
    while not progress.stopped() and not monitor.abortRequested():
        kodi.set_state(launch.FETCHING, '1')             # before the check, as going_first() does the reverse
        if _playing():
            quiet = 0
            progress.text(kodi.L(30654))
        elif quiet >= QUIET:
            return True
        kodi.set_state(launch.FETCHING)
        quiet += 1
        monitor.waitForAbort(1)
    return False


def _download(client, roms, token):
    """Returns the games that failed."""
    failed = []
    progress = Progress(sum(map(_size, roms)), token)
    try:
        for index, rom in enumerate(roms, 1):
            progress.game(index, len(roms), _names([rom]), _size(rom))
            while True:
                if not _wait(progress):
                    return failed
                try:
                    if _size(rom) > cache.spare():       # what was unpacked takes more than its download
                        raise ApiError('no room left')
                    launch.prepare(client.rom(rom['id']), client, progress, want_play=False)
                except AuthError:
                    raise
                except Exception as e:
                    if str(e) == 'cancelled':            # for a game: this one goes on after it
                        continue
                    kodi.log(traceback.format_exc())
                    failed.append(rom)
                finally:
                    kodi.set_state(launch.FETCHING)
                break
    finally:
        progress.close()
    return failed


def download(client):
    if kodi.state(RUNNING):
        if xbmcgui.Dialog().yesno(kodi.L(30038), kodi.L(30655)):
            kodi.set_state(RUNNING)
        return
    token = str(time.time())
    kodi.set_state(RUNNING, token)                       # before the question, so a second press can't start another
    try:
        _run(client, token)
    finally:
        if kodi.state(RUNNING) == token:
            kodi.set_state(RUNNING)


def _run(client, token):
    roms, unplayable = _wanted(client)
    if kodi.state(RUNNING) != token:                     # stopped while the list loaded
        return
    roms = _choose(roms, unplayable)
    if not roms:
        return
    packed = [r for r in roms if _packed(r)]
    ready = roms if not packed or launch.can_unpack(packed[0]) else [r for r in roms if r not in packed]
    launch.ask_sync()
    failed = _download(client, ready, token)
    done = [r for r in ready if r not in failed and cache.is_current(r)]
    result = kodi.L(30651, len(done), len(roms))
    if failed:
        kodi.error('{}. {}'.format(kodi.L(30652, _names(failed)), result))
    else:
        kodi.notify(result)
    if xbmc.getInfoLabel('Container.PluginName') == kodi.ADDON_ID:
        xbmc.executebuiltin('Container.Refresh')
