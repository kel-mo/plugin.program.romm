# -*- coding: utf-8 -*-
"""In-game save sync with RomM (slot "autosave"); Kodi save states are never synced."""
import os
import re
import shutil
import time
import zipfile
from datetime import datetime, timezone

import xbmcvfs

from . import cache, cores, kodi
from .api import ApiError, AuthError, md5_file

SLOT = 'autosave'
EXTS = ('srm', 'sav', 'rtc', 'eep', 'fla', 'mpk', 'sra', 'dsv', 'mcr', 'mcd', 'brm', 'nv')
SIDE_EXTS = {'rtc'}                                   # companions of the SRAM file, one save per slot
TABLE_FILE = kodi.data_file('core_saves.json')
STATE_FILE = kodi.profile_file('saves_state.json')
GAMES_DIR = 'special://profile/games'
KODI_SAVE = 'savedata.srm'
RC1_SAVESTATES = ('special://profile/Savestates/', 'special://masterprofile/Savestates/')
BUNDLE = '.scummvm.zip'                               # a ScummVM game's save files, carried as one
SAVE_PREFIX = {'sky': 'SKY-VM.'}                      # engines that don't name saves after the game id

_table = None


def core_entry(core_id):
    global _table
    if _table is None:
        _table = kodi.read_json(TABLE_FILE, {}) or {}
    return _table.get(core_id)


def _crc32(data):
    """Kodi's Crc32: MSB first, no reflection or final XOR."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
    return crc


def launched_first(rom_id, core_ids):
    """Candidates with the core the game was last pinned to first: its saves are where it reads them."""
    pinned = (cache.marker(rom_id) or {}).get('core')
    return [pinned] + [c for c in core_ids if c != pinned] if pinned in core_ids else list(core_ids)


def writes_content(core_ids):
    """True when one of these cores keeps progress inside the game files themselves."""
    return any((core_entry(c) or {}).get('writes_content') for c in core_ids)


def kodi_save(launch_path):
    """Kodi's in-game save for a game file, as CGameUtils::GetGameFolder names its folder."""
    parts = [p for p in re.split(r'[/\\]', launch_path) if p]
    if re.match(r'[A-Za-z]:|\\\\', launch_path):            # URIUtils::IsDOSPath: drive or server isn't keyed
        parts = parts[1:]
    name = parts[-1].replace('?', '_').encode('utf-8')      # CUtil::MakeLegalFileName
    if len(name) > 200:                                      # cut on a UTF-8 character boundary
        end = 200
        while end > 0 and name[end] & 0xC0 == 0x80:
            end -= 1
        name = name[:end]
    folder = '{}_{:08x}'.format(name.decode('utf-8'), _crc32('/'.join(parts[-3:]).encode('utf-8')))
    return os.path.join(xbmcvfs.translatePath(GAMES_DIR), folder, KODI_SAVE)


def carry_rc1_save(launch_path):
    """Move a Kodi 22.0rc1 in-game save (<file>.sav and .rtc) into its new folder, keeping its time."""
    new = kodi_save(launch_path)
    if os.path.exists(new):
        return None
    # ProfileManager::GetSavestatesFolder: profile folder when it has its own, else master
    for special in RC1_SAVESTATES:
        base = xbmcvfs.translatePath(special)
        if os.path.isdir(base):
            break
    else:
        return None
    old = os.path.join(base, 'InGameSaves', os.path.basename(launch_path))
    if not (os.path.isfile(old + '.sav') and os.path.getsize(old + '.sav')):
        return None
    try:
        kodi.ensure_dir(os.path.dirname(new))
        # SRAM last: once it is in place nothing is carried again
        for ext, dest in (('.rtc', os.path.splitext(new)[0] + '.rtc'), ('.sav', new)):
            if os.path.isfile(old + ext):
                shutil.copy2(old + ext, dest + '.part')
                os.replace(dest + '.part', dest)
                os.replace(old + ext, old + ext + '.carried')   # a later loss is RomM's to restore
    except OSError as e:
        kodi.log('saves: carrying {} failed: {}'.format(old, e))
        return None
    kodi.log('saves: carried {}.sav to {}'.format(old, new))
    return new


def core_dir(core_id):
    # game.libretro: <addon profile>/save (LibretroResources.cpp)
    return xbmcvfs.translatePath('special://profile/addon_data/{}/save/'.format(core_id))


def game_id(core_id):
    """The game ScummVM ran last, as scummvm.ini in its system folder records it."""
    ini = os.path.join(os.path.dirname(os.path.normpath(core_dir(core_id))), 'resources', 'system', 'scummvm.ini')
    try:
        with open(ini, encoding='utf-8', errors='replace') as f:
            for line in f:
                key, _, value = line.partition('=')
                if key.strip() == 'lastselectedgame' and value.strip():
                    return value.strip()
    except OSError:
        pass
    return None


def bundle_path(launch_path):
    stem = os.path.splitext(os.path.basename(launch_path))[0]
    return kodi.profile_file(os.path.join('save_bundles', stem + BUNDLE))


def _bundle(core_id, gid, launch_path):
    """Zip the game's save files, the same bytes for the same saves; its time is the newest save's."""
    base = core_dir(core_id)
    prefix = SAVE_PREFIX.get(gid, gid + '.').lower()
    try:
        names = sorted(n for n in os.listdir(base) if n.lower().startswith(prefix)
                       and os.path.isfile(os.path.join(base, n)))
    except OSError:
        return None
    if not names:
        return None
    dest = bundle_path(launch_path)
    kodi.ensure_dir(os.path.dirname(dest))
    with zipfile.ZipFile(dest + '.part', 'w', zipfile.ZIP_DEFLATED) as z:
        for n in names:
            path = os.path.join(base, n)
            info = zipfile.ZipInfo(n, time.localtime(os.path.getmtime(path))[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, 'rb') as f:
                z.writestr(info, f.read())
    os.replace(dest + '.part', dest)
    newest = max(os.path.getmtime(os.path.join(base, n)) for n in names)
    os.utime(dest, (newest, newest))
    return dest


def _unbundle(bundle, core_id):
    """Put a downloaded bundle's save files where ScummVM reads them."""
    base = core_dir(core_id)
    kodi.ensure_dir(base)
    with zipfile.ZipFile(bundle) as z:
        for info in z.infolist():
            name = os.path.basename(info.filename)
            if not name or info.is_dir():
                continue
            dest = os.path.join(base, name)
            with open(dest + '.part', 'wb') as f:
                f.write(z.read(info))
            os.replace(dest + '.part', dest)
            stamp = time.mktime(info.date_time + (0, 0, -1))
            os.utime(dest, (stamp, stamp))


def _exts(core_id):
    ext = (core_entry(core_id) or {}).get('ext')
    return ((ext,) if ext and ext not in EXTS else ()) + EXTS


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _ts(text):
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def launch_file(rom):
    marker = cache.marker(rom['id']) or {}
    if marker.get('launch') and os.path.exists(marker['launch']):
        return marker['launch']
    files = marker.get('files') or []
    return cache.pick_launch_file(files, cores.extensions(cores.rom_platform(rom))) if files else None


def local_files(launch_path, core_ids, gid=None):
    """Existing save files for a launch file: [(path, upload name)], Kodi's own first.
    gid: ScummVM's id for the game, whose save files go up as one bundle."""
    name = os.path.basename(launch_path)
    stem = os.path.splitext(name)[0]
    out = []
    path = kodi_save(launch_path)
    if os.path.isfile(path):
        out.append((path, stem + '.srm'))              # raw SRAM, same bytes as RetroArch .srm
    for core_id in core_ids:
        if (core_entry(core_id) or {}).get('bundle'):
            path = gid and _bundle(core_id, gid, launch_path)
            if path:
                out.append((path, stem + BUNDLE))
            continue
        if (core_entry(core_id) or {}).get('multi'):
            kodi.debug('saves: {} keeps folder saves, skipped'.format(core_id))
            continue
        base = core_dir(core_id)
        for ext in _exts(core_id):
            path = os.path.join(base, stem + '.' + ext)
            if os.path.isdir(path):
                kodi.log('saves: skipping folder save {}'.format(path))
            elif os.path.isfile(path) and ext not in SIDE_EXTS:
                out.append((path, os.path.basename(path)))
    return out


def target(launch_path, core_ids):
    """Where a download goes when this device has no save file yet, or None."""
    name = os.path.basename(launch_path)
    stem = os.path.splitext(name)[0]
    for core_id in core_ids:
        entry = core_entry(core_id)
        if entry is None:
            base = core_dir(core_id)
            found = [e for e in _exts(core_id) if os.path.isfile(os.path.join(base, stem + '.' + e))]
            entry = {'mode': 'core', 'ext': found[0]} if found else {'mode': 'kodi'}
        if entry.get('bundle'):
            return bundle_path(launch_path)
        if entry.get('multi') or entry.get('mode') == 'none':
            continue
        if entry.get('mode') == 'core':
            return os.path.join(core_dir(core_id), stem + '.' + (entry.get('ext') or 'srm'))
        return kodi_save(launch_path)
    return None


def _state():
    return kodi.read_json(STATE_FILE, {}) or {}


def _held(rom_id, save_id=None, clear=False):
    """Slot version this run opened, so repeated pushes rewrite it instead of adding versions."""
    state = _state()
    key = str(rom_id)
    if clear or save_id:
        if save_id:
            state[key] = save_id
        else:
            state.pop(key, None)
        kodi.write_json(STATE_FILE, state)
    return state.get(key)


def _upload(client, rom, path, name, slot, device_id, session_id, overwrite=False, op=None):
    with open(path, 'rb') as f:
        data = f.read()
    if not data:
        kodi.log('saves: not uploading empty {}'.format(path))
        return False
    rid = rom['id']
    if slot is None:
        client.upload_save(rid, name, data, None, None, device_id, session_id)
        return True
    held = _held(rid)
    if held and op and op.get('save_id') == held:
        try:
            client.update_save(held, name, data, device_id)
            return True
        except AuthError:
            raise
        except ApiError as e:
            if e.status != 404:
                raise
    # emulator omitted so the web player finds the same save
    saved = client.upload_save(rid, name, data, slot, None, device_id, session_id,
                               overwrite=overwrite, autocleanup=True) or {}
    if saved.get('id'):
        _held(rid, saved['id'])
    return True


def _archive(client, rom, path, name, device_id, session_id):
    """Preserve a losing local copy as an archival (null slot) save unless RomM already has it."""
    if not os.path.isfile(path) or not os.path.getsize(path):
        return
    digest = md5_file(path)
    if any(s.get('content_hash') == digest for s in client.saves(rom_id=rom['id'])):
        return
    stem, ext = os.path.splitext(name)
    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d %H-%M-%S')
    _upload(client, rom, path, '{} [{}]{}'.format(stem, stamp, ext), None, device_id, session_id)


def _download(client, op, dest, device_id, session_id):
    data = client.download_save(op['save_id'], device_id, session_id)
    if not data:
        kodi.log('saves: server copy of {} is empty, not written'.format(op.get('file_name')))
        return False
    kodi.ensure_dir(os.path.dirname(dest))
    if os.path.isfile(dest):
        shutil.copy2(dest, dest + '.bak')
    tmp = dest + '.part'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, dest)
    ts = _ts(op.get('server_updated_at'))
    if ts:
        os.utime(dest, (ts, ts))
    if dest.endswith(BUNDLE):
        _unbundle(dest, next(c for c, e in (_table or {}).items() if isinstance(e, dict) and e.get('bundle')))
    client.confirm_save_downloaded(op['save_id'], device_id)
    return True


def _server_wins(op, local_path):
    policy = kodi.setting('conflict_policy') or 'newest'
    if policy == 'server':
        return True
    if policy == 'kodi':
        return False
    server_ts = _ts(op.get('server_updated_at'))
    return server_ts is None or os.path.getmtime(local_path) <= server_ts


def note_game_id(rom_id, core_id=None):
    """Straight after a ScummVM game: remember which one it was, read from scummvm.ini."""
    marker = cache.marker(rom_id)
    core_id = core_id or (marker or {}).get('core')
    if not marker or not (core_entry(core_id) or {}).get('bundle'):
        return
    gid = game_id(core_id)
    if gid and gid != marker.get('scummvm_id'):
        marker['scummvm_id'] = gid
        kodi.write_json(cache.marker_path(rom_id), marker)


def _game_id(rom_id, core_ids, just_played):
    core_id = next((c for c in core_ids if (core_entry(c) or {}).get('bundle')), None)
    if not core_id:
        return None
    if just_played:
        note_game_id(rom_id, core_id)
    return (cache.marker(rom_id) or {}).get('scummvm_id')


def sync_rom(client, rom, device_id, direction, progress=None, *, launch_path=None, installed=None,
             just_played=False):
    """Negotiate and apply save operations for one ROM.

    rom: DetailedRomSchema dict (needs id, fs_name, platform_slug, platform_fs_slug).
    direction: 'pull' before launch (apply downloads only) or 'push' after playback
    (uploads, downloads and conflicts).
    Returns (uploaded, downloaded) counts. Raises ApiError on server failure.
    """
    rid = rom['id']
    launch_path = launch_path or launch_file(rom)
    if not launch_path:
        kodi.debug('saves: rom {} is not cached, nothing to sync'.format(rid))
        return 0, 0
    title = rom.get('name') or rom.get('fs_name') or str(rid)
    carry_rc1_save(launch_path)
    if progress:
        progress('{}: {}'.format(kodi.L(30720), title))
    core_ids = launched_first(rid, cores.candidates(cores.rom_platform(rom), installed))
    found = local_files(launch_path, core_ids, _game_id(rid, core_ids, just_played))
    usable = [(p, n) for p, n in found if os.path.getsize(p)]
    local = max(usable, key=lambda f: os.path.getmtime(f[0])) if usable else None
    if len(usable) > 1:
        kodi.log('saves: several saves for {}, using newest {}'.format(title, local[0]))
    entries = []
    if local:
        entries.append({'rom_id': rid, 'file_name': local[1], 'slot': SLOT, 'content_hash': md5_file(local[0]),
                        'updated_at': _iso(os.path.getmtime(local[0])),
                        'file_size_bytes': os.path.getsize(local[0])})
    if direction == 'pull':
        _held(rid, clear=True)                         # new run, new slot version
    result = client.negotiate_sync(device_id, entries, [rid]) or {}
    session_id = result.get('session_id')
    dest = local[0] if local else (found[0][0] if found else target(launch_path, core_ids))
    name = local[1] if local else os.path.splitext(os.path.basename(launch_path))[0] + '.srm'
    uploaded = downloaded = done = failed = 0
    for op in result.get('operations') or []:
        if op.get('rom_id') != rid or op.get('slot') != SLOT:
            continue
        action = op.get('action')
        try:
            if action == 'upload' and local and direction == 'push':
                if _upload(client, rom, local[0], name, SLOT, device_id, session_id, op=op):
                    uploaded += 1
            elif action == 'download' and op.get('save_id'):
                if not dest:
                    kodi.log('saves: no save location for {} with {}'.format(title, core_ids or 'no core'))
                    continue
                if local:
                    _archive(client, rom, local[0], name, device_id, session_id)
                if _download(client, op, dest, device_id, session_id):
                    downloaded += 1
            elif action == 'conflict' and local and op.get('save_id'):
                if _server_wins(op, local[0]):
                    _archive(client, rom, local[0], name, device_id, session_id)
                    if _download(client, op, dest, device_id, session_id):
                        downloaded += 1
                    kodi.notify(kodi.L(30723, title, 'RomM'))
                elif direction == 'push':
                    # RomM keeps the older slot version, so the server copy survives
                    if _upload(client, rom, local[0], name, SLOT, device_id, session_id, overwrite=True):
                        uploaded += 1
                    kodi.notify(kodi.L(30723, title, 'Kodi'))
                else:
                    kodi.log('saves: conflict for {}, keeping local copy until playback ends'.format(title))
                    continue
            else:
                continue
            done += 1
        except AuthError:
            raise
        except (ApiError, OSError) as e:
            failed += 1
            kodi.log('saves: {} failed for {}: {}'.format(action, title, e))
    if session_id:
        client.complete_sync(session_id, done, failed)
    kodi.log('saves: {} {}: {} uploaded, {} downloaded, {} failed'.format(direction, title, uploaded,
                                                                          downloaded, failed))
    return uploaded, downloaded


def sync_all(client, device_id, progress=None):
    """Negotiate every cached ROM, one at a time (settings button "Sync saves now")."""
    installed = cores.installed_clients()
    uploaded = downloaded = 0
    for rid in sorted(cache.cached_ids()):
        marker = cache.marker(rid) or {}
        rom = {'id': rid, 'name': marker.get('name'), 'fs_name': marker.get('fs_name'),
               'platform_slug': marker.get('platform_slug'), 'platform_fs_slug': marker.get('platform_fs_slug')}
        try:
            up, down = sync_rom(client, rom, device_id, 'push', progress, installed=installed)
        except AuthError:
            raise
        except (ApiError, OSError) as e:
            kodi.log('saves: sync failed for rom {}: {}'.format(rid, e))
            continue
        uploaded += up
        downloaded += down
    return uploaded, downloaded
