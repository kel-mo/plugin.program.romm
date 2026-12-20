# -*- coding: utf-8 -*-
"""Background service: tracks RetroPlayer playback of cached games for play sessions and
save sync, makes game backdrops, and draws the tiles each day."""
import os
import threading
import time
import traceback
from collections import deque

import xbmc
import xbmcaddon

from . import auth, cache, device, fanart, kodi, tiles
from .api import ApiError, AuthError, RommClient
from .sessions import SERVICE_TIMEOUT, PlayTracker

TILE_START = 30                          # seconds after start before drawing tiles, so Kodi settles first
TILE_CHECK = 60                          # seconds between checks for a new day or the setting turned on
TILE_RETRY = 900                         # seconds to wait after the server gave no pictures
PENDING_FILE = kodi.profile_file('saves_pending.json')
RETRY_AFTER = (60, 120, 300, 600)       # seconds before each retry of a save sync RomM didn't answer
GIVE_UP = 30 * 60                       # unreachable this long: say the sync failed


class Monitor(xbmc.Monitor):
    def onSettingsChanged(self):
        """Kodi reloads only the first Addon object of an id, maybe not ours."""
        kodi.ADDON = xbmcaddon.Addon()


class GamePlayer(xbmc.Player):
    """Callbacks run on Kodi's thread: only queue events, the main loop does the I/O."""

    def __init__(self):
        super().__init__()
        self.events = deque()

    def _started(self):
        try:
            if not self.isPlayingGame():
                return
            try:
                path = self.getPlayingFile()
            except Exception:                       # RuntimeError when nothing plays any more
                return
            rom_id = cache.rom_id_for_path(path)
            if rom_id is not None:
                self.events.append(('start', rom_id))
        except Exception:
            kodi.log(traceback.format_exc())

    def _stopped(self):
        self.events.append(('stop', None))

    def onAVStarted(self):
        self._started()

    def onPlayBackStarted(self):
        self._started()

    def onPlayBackStopped(self):
        self._stopped()

    def onPlayBackEnded(self):
        self._stopped()

    def onPlayBackError(self):
        self._stopped()


def _busy(e):
    """RomM didn't answer, or failed on its side: worth another go later, unlike a refused request."""
    return not isinstance(e, AuthError) and (e.status is None or e.status >= 500)


def _hold(rom_id, pending):
    held = pending.setdefault(str(rom_id), {'since': time.time(), 'tries': 0})
    held['next'] = time.time() + RETRY_AFTER[min(held['tries'], len(RETRY_AFTER) - 1)]
    held['tries'] += 1


def _keep(pending):
    if pending:
        kodi.write_json(PENDING_FILE, pending)
    elif os.path.exists(PENDING_FILE):
        os.remove(PENDING_FILE)


def push_saves(rom_id, just_played=True):
    """Sync a game's saves after playback; when RomM is busy or unreachable, retry later without a fuss."""
    from . import saves
    if just_played:
        saves.note_game_id(rom_id)                      # before the network: a retry needs it too
    pending = kodi.read_json(PENDING_FILE) or {}
    client = RommClient(timeout=SERVICE_TIMEOUT)
    try:
        rom = client.rom(rom_id)
        uploaded, downloaded = device.with_device(
            client, lambda device_id: saves.sync_rom(client, rom=rom, device_id=device_id, direction='push',
                                                      just_played=just_played))
    except ApiError as e:
        if _busy(e):
            kodi.log('save sync for rom {} will be retried: {}'.format(rom_id, e))
            _hold(rom_id, pending)
        else:
            kodi.log('save sync for rom {} failed: {}'.format(rom_id, e))
            kodi.error(kodi.L(30722))
            pending.pop(str(rom_id), None)
        _keep(pending)
        return False
    except Exception:
        kodi.log('save sync for rom {} failed: {}'.format(rom_id, traceback.format_exc()))
        return False
    if pending.pop(str(rom_id), None):
        _keep(pending)
    if uploaded + downloaded:
        kodi.notify(kodi.L(30721, uploaded, downloaded), time=2500)
    return True


def retry_saves(tracker):
    """Retry the save syncs RomM didn't answer, then the play sessions waiting with them."""
    pending = kodi.read_json(PENDING_FILE) or {}
    now = time.time()
    for rom_id, held in list(pending.items()):
        if held.get('next', 0) > now:
            continue
        if not syncs_saves():
            return
        if now - held.get('since', now) > GIVE_UP:
            kodi.log('save sync for rom {} given up after {} tries'.format(rom_id, held.get('tries')))
            pending.pop(rom_id)
            _keep(pending)
            kodi.error(kodi.L(30722))
            continue
        if push_saves(int(rom_id), just_played=False):
            tracker.flush()


def syncs_saves():
    """Nothing syncs before the user was asked."""
    return kodi.setting_bool('sync_asked') and kodi.setting_bool('sync_saves')


def step(player, tracker):
    if not auth.is_paired():
        player.events.clear()
        return
    if not player.events and tracker.rom_id is not None and not player.isPlayingGame():
        player.events.append(('stop', None))        # missed callback
    while player.events:
        event, rom_id = player.events.popleft()
        if event == 'start':
            tracker.start(rom_id)
            continue
        played = tracker.rom_id
        tracker.stop()
        if played is not None and syncs_saves():
            push_saves(played)
    tracker.tick()
    if tracker.rom_id is None and os.path.exists(PENDING_FILE):
        retry_saves(tracker)


def draw_tiles():
    """On its own thread, so slow fetches never hold up play tracking or save sync."""
    monitor = xbmc.Monitor()
    wait = TILE_START
    while not monitor.waitForAbort(wait):
        wait = TILE_CHECK
        url, token = kodi.fresh_setting('server_url'), kodi.fresh_setting('token')
        if url and token and tiles.due():
            try:
                if not tiles.refresh(RommClient(url, token, timeout=SERVICE_TIMEOUT), monitor):
                    wait = TILE_RETRY
            except Exception:                       # never take the service down with it
                kodi.log('tiles failed: {}'.format(traceback.format_exc()))
                wait = TILE_RETRY


def run():
    monitor = Monitor()
    player = GamePlayer()
    tracker = PlayTracker()
    drawer = threading.Thread(target=draw_tiles, daemon=True)
    drawer.start()
    maker = threading.Thread(target=fanart.serve, args=(monitor,), daemon=True)
    maker.start()
    kodi.log('service started')
    while not monitor.waitForAbort(1):
        try:
            step(player, tracker)
        except Exception:
            kodi.log(traceback.format_exc())
    # Kodi is shutting down: no network from here on, only queue the open session to disk.
    # Pending uploads flush after the next game; the server-side heartbeat expires by itself.
    try:
        tracker.stop(network=False)
    except Exception:
        kodi.log(traceback.format_exc())
    drawer.join(SERVICE_TIMEOUT)
    maker.join(SERVICE_TIMEOUT)

