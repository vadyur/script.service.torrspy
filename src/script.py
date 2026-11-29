# -*- coding: utf-8 -*-

import sys, json
#from vdlib.scrappers.movieapi import imdb_cast
from sys import version_info
from time import sleep, time
from typing import Dict, Optional, Tuple

from vdlib.kodi.jsonrpc_requests import Files
from vdlib.kodi.video_info import Art, VideoInfo

MINUTES = 60
HOURS = 3600
DAYS = HOURS * 24

from vdlib.util import filesystem, urlparse, parse_qs
from vdlib.torrspy.info import addon_set_setting, addon_setting, addon_title, make_path_to_base_relative, load_video_info, save_video_info, save_art, addon_base_path, settings_get_save_position
from vdlib.torrspy.player_video_info import PlayerVideoInfo
from .links import _ts_settings, is_torrserver_url, is_torrserve_v1_link, is_torrserve_v2_link, playing_torrserver_source

# Тяжёлые модули (requests, bs4/TMDB в detect, strm_utils, torrserve_stream.engine) импортируются
# внутри функций: script.py запускается через RunScript на каждое действие, и на слабых приставках
# импорт всего сразу занимал несколько секунд.
_LAZY_NAMES = {
    'detect_tvshow': 'vdlib.torrspy.detect', 'is_video': 'vdlib.torrspy.detect',
    'extract_filename': 'vdlib.torrspy.detect', 'extract_title_date': 'vdlib.torrspy.detect',
    'extract_original_title_year': 'vdlib.torrspy.detect', 'update_video_info_from_tmdb': 'vdlib.torrspy.detect',
    'save_movie': 'vdlib.torrspy.strm_utils', 'save_tvshow': 'vdlib.torrspy.strm_utils',
    'save_movie_strm': 'vdlib.torrspy.strm_utils', 'save_tvshow_strms': 'vdlib.torrspy.strm_utils',
    'Engine': 'torrserve_stream.engine',
}


def __getattr__(name):
    # `from src.script import save_tvshow` и т.п. снаружи продолжают работать (PEP 562)
    module = _LAZY_NAMES.get(name)
    if module is None:
        raise AttributeError(name)
    import importlib
    return getattr(importlib.import_module(module), name)


def log(s):
    from vdlib.torrspy import _unit_log
    _unit_log('script.py', s)

def alert(s):
    import xbmcgui
    xbmcgui.Dialog().ok(addon_title(), s)

def get_params(url):
    res = urlparse(url)
    return parse_qs(res.query)

def get_recent_episodes(fields):
    import datetime
    today = datetime.date.today()
    today.strftime('%Y-%m-%d')

    from vdlib.kodi.jsonrpc_requests import VideoLibrary

    filter = {
        "operator": "startswith",
        "field": "dateadded",
        "value": today.strftime('%Y-%m-%d')
    }
    limits = {
        "start": 0,
        "end": 100
    }
    sort = {
        "method": "dateadded",
        "order": "descending"
    }
    properties = [
        "title",
        "thumbnail",
        "playcount",
        "lastplayed",
        "dateadded",
        "episode",
        "season",
        "rating",
        "file",
        "cast",
        "showtitle",
        "tvshowid",
        "uniqueid",
        "resume",
        "firstaired",
        "fanart"
    ]
    result = VideoLibrary.GetEpisodes(filter=filter, limits=limits, sort=sort, properties=fields)

def make_valid_video_info(video_info: VideoInfo):
    if not video_info:
        return

    def list_of(l, t):
        if not isinstance(l, list):
            return False
        for item in l:
            if not isinstance(item, t):
                return False
        return True

    def string_or_list(v):  return isinstance(v, str) or list_of(v, str)
    def string_list(v):     return list_of(v, str)
    def string(v):          return isinstance(v, str)
    def integer(v):         return isinstance(v, int)
    def _float(v):          return isinstance(v, float)
    def _list(v):           return isinstance(v, list)

    validators = {
        "genre": string_or_list,
        "country": string_or_list,
        "year": integer,
        "episode": integer,             # integer (4)
        "season": integer,              # integer (1)
        "sortepisode": integer,         # integer (4)
        "sortseason": integer,          # integer (1)
        "episodeguide": string,         # string (Episode guide)
        "showlink": string_or_list,     # string (Battlestar Galactica) or list of strings (["Battlestar Galactica", "Caprica"])
        "top250": integer,              # integer (192)
        "setid": integer,               # integer (14)
        "tracknumber": integer,         # integer (3)
        "rating": _float,               # float (6.4) - range is 0..10
        "userrating": integer,          # integer (9) - range is 1..10 (0 to reset)
        "playcount": integer,           # integer (2) - number of times this item has been played
        "overlay": integer,             # integer (2) - range is ``0..7``. See Overlay icon types for values
        "cast": _list,                 # list (["Michal C. Hall","Jennifer Carpenter"]) - if provided a list of tuples cast will be interpreted as castandrole
        "castandrole": _list,          # list of tuples ([("Michael C. Hall","Dexter"),("Jennifer Carpenter","Debra")])
        "director": string_or_list,    # string (Dagur Kari) or list of strings (["Dagur Kari", "Quentin Tarantino", "Chrstopher Nolan"])
        "mpaa": string,                # string (PG-13)
        "plot": string,                # string (Long Description)
        "plotoutline": string,         # string (Short Description)
        "title": string,               # string (Big Fan)
        "originaltitle": string,       # string (Big Fan)
        "sorttitle": string,           # string (Big Fan)
        "duration": integer,           # integer (245) - duration in seconds
        "studio": string_or_list,      # string (Warner Bros.) or list of strings (["Warner Bros.", "Disney", "Paramount"])
        "tagline": string,             # string (An awesome movie) - short description of movie
        "writer": string,              # string (Robert D. Siegel) or list of strings (["Robert D. Siegel", "Jonathan Nolan", "J.K. Rowling"])
        "tvshowtitle": string,         # string (Heroes)
        "premiered": string,           # string (2005-03-04)
        "status": string,              # string (Continuing) - status of a TVshow
        "set": string,                 # string (Batman Collection) - name of the collection
        "setoverview": string,         # string (All Batman movies) - overview of the collection
        "tag": string,                 # string (cult) or list of strings (["cult", "documentary", "best movies"]) - movie tag
        "imdbnumber": string,          # string (tt0110293) - IMDb code
        "code": string,                # string (101) - Production code
        "aired": string,               # string (2008-12-07)
        "credits": string,             # string (Andy Kaufman) or list of strings (["Dagur Kari", "Quentin Tarantino", "Chrstopher Nolan"]) - writing credits
        "lastplayed": string,          # string (Y-m-d h:m:s = 2009-04-05 23:16:04)
        "album": string,               # string (The Joshua Tree)
        "artist": string_list,         # list (['U2'])
        "votes": string,               # string (12345 votes)
        "path": string,                # string (/home/user/movie.avi)
        "trailer": string,             # string (/home/user/trailer.avi)
        "dateadded": string,           # string (Y-m-d h:m:s = 2009-04-05 23:16:04)
        "mediatype": string,           # string - "video", "movie", "tvshow", "season", "episode" or "musicvideo"
        "dbid": integer                # integer (23) - Only add this for items which are part of the local db. You also need to set the correct 'mediatype'!
    }

    keys_to_remove = []
    for k, v in video_info.items():
        if k not in validators:
            keys_to_remove.append(k)
        else:
            check = validators[k]
            if not check(v):
                keys_to_remove.append(k)

    for k in keys_to_remove:
        del video_info[k]


def set_listitem_info(item, video_info: VideoInfo, art: Art):
    """Use the same metadata/ID contract for playback and playlist items."""
    if video_info:
        # Validation is for setInfo only; keep IDs in the source metadata.
        uniqueids = video_info.get('uniqueid') or {}
        info = dict(video_info)
        make_valid_video_info(info)
        item.setInfo('video', info) # type: ignore
        log("TorrSpy: setInfo mediatype=%s" % info.get('mediatype'))

        ids = {
            key: str(value) for key, value in uniqueids.items()
            if value and str(value) != 'None'
        }
        if ids:
            log("TorrSpy: ids=%s" % ids)
            if info.get('mediatype') == 'episode':
                item.setProperty('script.simkl.ids', json.dumps(ids))
                if ids.get('tvdb'):
                    ids['tvdbshow'] = ids['tvdb']
            log("TorrSpy: setUniqueIDs=%s" % ids)
            tag = item.getVideoInfoTag()
            if hasattr(tag, 'setUniqueIDs'):
                tag.setUniqueIDs(ids)
            else:
                item.setUniqueIDs(ids) # type: ignore

        if info.get('title'):
            item.setLabel(info['title'])
    if art:
        item.setArt(art) # type: ignore


def get_info() -> Optional[Tuple[VideoInfo, Art]]:
    from torrserve_stream.engine import Engine
    from vdlib.torrspy.detect import (
        detect_tvshow, extract_filename, extract_season_episode, update_video_info_from_tmdb,
    )
    log('---TorrSpy: get_info---')
    import xbmc, xbmcgui

    player = xbmc.Player()

    for _ in range(20):
        if player.isPlaying() and player.getPlayingFile():
            break
        xbmc.sleep(100)

    if not player.isPlaying():
        return

    playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
    if playlist.size() > 1 and is_torrserver_url(player.getPlayingFile()):
        position = playlist.getposition()
        if (0 <= position < playlist.size()
                and playlist[position].getPath() == player.getPlayingFile()):
            return enrich_playlist(player, playlist)

    item = xbmcgui.ListItem()

    url = player.getPlayingFile()
    item.setPath(url)

    hash = Engine.extract_hash_from_play_url(url)
    engine = Engine(hash=hash, host=_ts_settings().host, port=_ts_settings().port, auth=_ts_settings().auth)
    engine._wait_for_data()

    video_info: VideoInfo = get_video_info_from_engine(engine)

    art: Art = engine.get_art() # type: ignore

    # saved_video_info = load_video_info(hash)
    # if saved_video_info:
    #     video_info = saved_video_info

    if not video_info:
        video_info = detect_video_info_from_title(engine.title)

    filename = extract_filename(url)
    if not video_info:
        video_info = detect_video_info_from_filename(filename)

    season, episode = extract_season_episode(filename or "")
    if season is not None and episode is not None:
        video_info.update(mediatype="episode", season=season, episode=episode)

    def update_listitem(video_info: VideoInfo, art: Art):
        log("TorrSpy: update_listitem")
        set_listitem_info(item, video_info, art)
        player.updateInfoTag(item)

    log('---TorrSpy---')
    log(player.getPlayingFile())

    update_listitem(video_info, art)

    if 'imdbnumber' not in video_info or 'director' not in video_info:
        isTVShow = (
            video_info.get("mediatype") in ("tv", "tvshow", "season", "episode")
            or detect_tvshow(engine.title or "")
            or None
        )

        update_video_info_from_tmdb(video_info, art, url=url, isTVshow=isTVShow)
        update_listitem(video_info, art)

    # save_video_info(hash, video_info)
    save_art(hash, art)

    return video_info, art


def enrich_playlist(player=None, playlist=None) -> Optional[Tuple[VideoInfo, Art]]:
    """Enrich only the current and next TorrServer entries, without reordering."""
    import xbmc
    from torrserve_stream.engine import Engine
    from vdlib.torrspy.detect import (
        detect_tvshow, extract_filename, extract_season_episode,
        update_video_info_from_tmdb, update_video_info_episode_from_tmdb,
    )

    player = player if player is not None else xbmc.Player()
    playlist = playlist if playlist is not None else xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
    current = playlist.getposition()
    size = playlist.size()
    if not player.isPlayingVideo() or current < 0 or current >= size:
        return
    try:
        current_url = player.getPlayingFile()
    except RuntimeError:
        return
    if not is_torrserver_url(current_url) or playlist[current].getPath() != current_url:
        return

    log('---TorrSpy: enrich_playlist current={} size={}---'.format(current, size))
    result = None

    def still_current(pos, url):
        try:
            return (player.isPlayingVideo() and player.getPlayingFile() == current_url
                    and playlist.getposition() == current and playlist.size() == size
                    and playlist[current].getPath() == current_url
                    and playlist[pos].getPath() == url)
        except (RuntimeError, IndexError):
            return False

    for pos in range(current, min(size, current + 2)):
        try:
            item = playlist[pos]
            url = item.getPath()
            if not still_current(pos, url):
                log('Enrich: playback/playlist changed, stopping')
                return result
            if not is_torrserver_url(url):
                continue
            tag = item.getVideoInfoTag()
            if (item.getProperty('torrspy.playlist.metadata') == '1'
                    or tag.getOriginalTitle() or tag.getDbId() > 0):
                log('Enrich: pos={} already has metadata'.format(pos))
                continue

            engine = Engine(hash=Engine.extract_hash_from_play_url(url),
                            **_ts_settings().engine_args)
            engine._wait_for_data()
            video_info = dict(get_video_info_from_engine(engine)
                              or detect_video_info_from_title(engine.title or '')
                              or detect_video_info_from_filename(extract_filename(url))
                              or {})
            art = engine.get_art() or {}
            season, episode = extract_season_episode(extract_filename(url) or '')
            is_episode = season is not None and episode is not None
            if 'imdbnumber' not in video_info or 'director' not in video_info:
                is_tvshow = (is_episode
                             or video_info.get('mediatype') in ('tv', 'tvshow', 'season', 'episode')
                             or detect_tvshow(engine.title or '') or None)
                update_video_info_from_tmdb(video_info, art, url=url, isTVshow=is_tvshow)

            # Cached TorrServer metadata can describe the show, not this file.
            if is_episode:
                tmdb_id = (video_info.get('uniqueid') or {}).get('tmdb')
                episode_matches = (video_info.get('mediatype') == 'episode'
                                   and video_info.get('season') == season
                                   and video_info.get('episode') == episode)
                if not episode_matches and tmdb_id and str(tmdb_id) != 'None':
                    video_info['mediatype'] = 'tvshow'
                    if video_info.get('tvshowtitle'):
                        video_info['title'] = video_info['tvshowtitle']
                    update_video_info_episode_from_tmdb(video_info, tmdb_id, url)
                video_info.update(mediatype='episode', season=season, episode=episode)

            if not still_current(pos, url):
                log('Enrich: playback/playlist changed after lookup, discarding pos={}'.format(pos))
                return result
            if not video_info:
                continue

            # PlayList[pos] wraps the existing CFileItem (Kodi 19+). Mutating it
            # preserves queue order, duplicate URLs and unrelated item properties.
            set_listitem_info(item, video_info, art)
            item.setProperty('torrspy.playlist.metadata', '1')
            if pos == current:
                player.updateInfoTag(item)
                result = video_info, art
                save_art(Engine.extract_hash_from_play_url(url), art)
            log('Enrich: pos={} title={!r} season={} episode={}'.format(
                pos, video_info.get('title'), video_info.get('season'), video_info.get('episode')))
        except Exception as e:
            log('Enrich: pos={} failed: {}'.format(pos, str(e)))

    return result

def detect_video_info_from_filename(filename) -> VideoInfo:
    from vdlib.torrspy.detect import extract_title_date
    log('Extract info')
    title, year = extract_title_date(filename)
    video_info: VideoInfo = {}
    if year:
        video_info['year'] = int(year)
    if title:
        video_info['title'] = title
    return video_info

def get_video_info_from_engine(engine, data=None) -> VideoInfo:
    log('Get info from TorrServer')
    video_info = engine._get_video_info_from_data(data) if data else engine.get_video_info()
    #if video_info:
    #    update_video_info(video_info)
    return video_info

def detect_video_info_from_title(title) -> VideoInfo:
    from vdlib.torrspy.detect import extract_original_title_year
    r = extract_original_title_year(title)
    return r

def open_settings():
    import xbmcaddon
    addon = xbmcaddon.Addon()
    addon.openSettings()

def test_settings():
    from vdlib.util.log import debug
    from vdlib.torrspy.info import addon_setting, add_movies_to_lib, add_tvshows_to_lib
    settings = ["base_path", "add_movies_to_lib", "add_tvshows_to_lib",
                "add_all_from_torserver", "save_position", "tmdb_language"]
    for setting in settings:
        debug(setting + ': ' + addon_setting(setting))

    debug(add_movies_to_lib())
    debug(add_tvshows_to_lib())

def create_playlists():
    from vdlib.kodi.compat import translatePath
    src_dir = translatePath('special://home/addons/script.service.torrspy/resources/playlists')
    dst_dir = translatePath('special://profile/playlists/video')

    from xbmcvfs import copy, listdir
    from os.path import join
    _, files = listdir(src_dir)
    for file in files:
        copy(join(src_dir, file), join(dst_dir, file))

    from xbmc import executebuiltin
    executebuiltin('ActivateWindow(Videos, {}, return)'.format('special://profile/playlists/video'))

def create_sources():
    from xbmcgui import Dialog
    from xbmc import executebuiltin
    from vdlib.util.lang import translate_torrspy as trans

    base_path = addon_base_path()
    restart_msg = trans(32030)

    from vdlib.kodi.sources import create_movies_and_tvshows
    if create_movies_and_tvshows(base_path,
                                 scrapper='metadata.themoviedb.org.python',
                                 scrapper_tv='metadata.tvshows.themoviedb.org.python',
                                 suffix=' - TorrSpy',
                                 translates={'movies': trans(32034), 'tvshows': trans(32035)}):

        if Dialog().yesno(addon_title(), restart_msg):
            executebuiltin('Quit')

def load_pos_from_tsc_next(play_url):
    from torrserve_stream.engine import Engine
    log('load_pos_from_tsc_next: play_url = {}'.format(play_url))
    if not play_url:
        return 0

    try:
        hash = Engine.extract_hash_from_play_url(play_url)
        engine = Engine(hash=hash, **_ts_settings().engine_args)
        engine._wait_for_data()

        filename = Engine.extract_filename_from_play_url(play_url)
        index = engine.get_ts_index(filename)    # 0-based
        if index is None:
            log('Could not find index for file: {}'.format(filename))
            return 0

        gen_file = f'plugin://plugin.video.torrserve-next/?action=play&hash={hash}&sort_index={index}'
    except Exception as e:
        log('Error in load_pos_from_tsc_next: {}'.format(str(e)))
        return 0

    result = Files.GetFileDetails(file=gen_file, media='video', properties=['resume'])
    log(result)

    if result:
        resume = result.get('filedetails', {}).get('resume', {})

        if resume and resume.get('position', 0) > 0:
            local_position = resume.get('position', 0)
            log('Using local position: {}'.format(local_position))

            # Local -> seek
            return local_position

        remote_position = engine.get_viewed_position(index)

        if remote_position is not None and remote_position > 0:
            log('Using TorrServer position: {}'.format(remote_position))
            return remote_position

    return 0

def save_pos_to_tsc_next(position, totaltime, play_url):

    from torrserve_stream.engine import Engine
    if not settings_get_save_position():
        return

    log('save_pos_to_tsc_next: time = {}, totaltime = {}, play_url = {}'.format(position, totaltime, play_url))
    if not position or not play_url:
        return

    if totaltime and position > totaltime:
        log('save_pos_to_tsc_next: position > totaltime, skip')
        return

    try:
        hash = Engine.extract_hash_from_play_url(play_url)
        engine = Engine(hash=hash, **_ts_settings().engine_args)
        engine._wait_for_data()

        filename = Engine.extract_filename_from_play_url(play_url)
        index = engine.get_ts_index(filename)    # 0-based
        if index is None:
            log('Could not find index for file: {}'.format(filename))
            return

        gen_file = f'plugin://plugin.video.torrserve-next/?action=play&hash={hash}&sort_index={index}'
    except Exception as e:
        log('Error in save_pos_to_tsc_next: {}'.format(str(e)))
        return

    result = Files.SetFileDetails(file=gen_file, media='video', resume={
        'position': position,
        'total': totaltime
    })

    log(result)
    engine.set_viewed_position(index, position)

def save_playback_position(player_video_info_str):
    log("=== save_playback_position ===")

    try:
        pvi = PlayerVideoInfo(None)
        pvi.loads(player_video_info_str)

        if not pvi.play_url:
            log("save_playback_position: no play_url")
            return

        if pvi.time is None or pvi.total_time is None:
            log("save_playback_position: no playback time")
            return

        if pvi.time <= 0 or pvi.total_time <= 0:
            log("save_playback_position: invalid playback time")
            return

        save_pos_to_tsc_next(
            pvi.time,
            pvi.total_time,
            pvi.play_url
        )

    except Exception as e:
        log(
            "Error in save_playback_position: {}".format(str(e))
        )

def end_playback(player_video_info_str):
    from vdlib.torrspy.strm_utils import save_movie, save_tvshow
    log("=== end_playback ===")

    pvi = PlayerVideoInfo(None)
    pvi.loads(player_video_info_str)

    video_info  = pvi.video_info
    play_url    = pvi.play_url
    sort_index  = pvi.sort_index

    log("  play_url = {}".format(play_url))

    if pvi.time and pvi.total_time:
        save_pos_to_tsc_next(pvi.time, pvi.total_time, play_url)

    if not video_info:
        log('video_info does not exists')
        return

    if video_info.get('dbid', 0) > 0:
        log('media already in medialibrary')
        return

    if pvi.time and pvi.total_time:
        percent = pvi.time / pvi.total_time * 100
        log('percent is {}'.format(percent))
        log('pvi.time is {}'.format(pvi.time))

        if pvi.media_type == 'movie':
            if pvi.time >= 180 and percent < 90:
                save_movie(pvi)
        elif pvi.media_type == 'tvshow' or pvi.media_type == 'episode':
            if pvi.time >= 180:
                save_tvshow(pvi)

        log("media_type = '{}'".format(pvi.media_type))

def get_hash(item):
    return item.get('Hash', item['hash'])

def get_mem_setting(key):
    try:
        import xbmcgui
        window = xbmcgui.Window(10000)
        value = window.getProperty(key)
        log(u'{} is {}'.format(key, value))
        return value
    except AttributeError:
        return addon_setting(key)

def set_mem_setting(key, value):
    try:
        import xbmcgui
        window = xbmcgui.Window(10000)
        window.setProperty(key, value)
        #log('{} set to {}'.format(key, value))
    except AttributeError:
        addon_set_setting(key, value)

class ProcessedItems(object):
    def __init__(self):
        self.items = []
        self.path = make_path_to_base_relative('.data/processed_items.json')

    def load(self):
        import errno
        try:
            if filesystem.exists(self.path):
                with filesystem.fopen(self.path, 'r') as f:
                    self.items = json.load(f)
        #except FileNotFoundError:
        except EnvironmentError as e:
            if e.errno != errno.ENOENT:
                raise
        self.time_touch()

    def save(self):
        with filesystem.fopen(self.path, 'w') as f:
            json.dump(self.items, f)
        self.time_touch()

    def time_touch(self):
        set_mem_setting('torrspy_processed_time', str(time()))

    def is_time_expired(self):
        t = get_mem_setting('torrspy_processed_time')
        try:
            t = float(t)
            return time() > t + 1 * MINUTES
        except ValueError:
            return True

    def is_processed(self, list_item):
        # type: (dict) -> bool
        self.time_touch()
        for item in self.items:
            if get_hash(item) == get_hash(list_item):
                if 'next_attempt' in item:
                    return time() < item.get('next_attempt')
                return True
        return False

    def set_processed(self, list_item, timeout=None):
        # type: (dict, Optional[float]) -> bool
        data = list_item.v2 if hasattr(list_item, 'v2') else list_item # type: ignore
        if timeout:
            data['next_attempt'] = time() + timeout

        self.items = [ item for item in self.items if get_hash(item) != get_hash(list_item) ]
        self.items.append(data)
        self.time_touch()
        return timeout==None


def try_append_torrent_to_media_library(list_item, engine, processed_items):
    # type: (dict, Engine, ProcessedItems) -> bool
    import requests
    from vdlib.torrspy.detect import extract_original_title_year, extract_title_date, is_video, update_video_info_from_tmdb
    from vdlib.torrspy.strm_utils import save_movie_strm, save_tvshow_strms
    if processed_items.is_processed(list_item):
        return False

    hash = list_item['Hash']
    engine.hash = hash

    ts = {}
    log('Getting files list')
    for n in range(20):
        try:
            ts = engine.torrent_stat()
            if 'Files' in ts:
                log("Files list exists")
                break
        except requests.exceptions.ConnectionError:
            pass
        sleep(1)
        processed_items.time_touch()

    if 'Files' not in ts:
        log("Files list does't exists!!!")
        return processed_items.set_processed(list_item, 1 * HOURS)

    video_info: VideoInfo = {}
    data = list_item.get('data')
    if data is None:
        data = list_item.get('Info')
    if data:
        video_info = get_video_info_from_engine(engine, data)

    if not video_info:
        title = list_item.get('title')
        if not title:
            return processed_items.set_processed(list_item, 1 * DAYS)
        video_info = extract_original_title_year(title) if title else {}
        #update_video_info(video_info)

    if not video_info:
        video_info = load_video_info(hash)

    needed_fields = set(['imdbnumber', 'mediatype', 'originaltitle'])
    def keys():
        return video_info.keys()
    if needed_fields & keys() != needed_fields:
        update_video_info_from_tmdb(video_info)
        if needed_fields & keys() != needed_fields:
            return processed_items.set_processed(list_item, 1 * DAYS)

    save_video_info(hash, video_info)

    for n in range(5):
        try:
            if video_info.get('mediatype') == 'movie':
                play_file = {}
                for file in engine.files(ts):
                    if file['size'] > play_file.get('size', 0) and is_video(file['path']):
                        play_file = file
                if play_file:
                    _, year = extract_title_date(play_file['path'])
                    if year and year != str(video_info.get('year')):
                        return processed_items.set_processed(list_item, 1 * DAYS)

                    sort_index = play_file['file_id']    # 0-based
                    play_url = engine.play_url(sort_index, ts)
                    originaltitle = video_info.get('originaltitle')
                    year = video_info.get('year')

                    if originaltitle and year:
                        save_movie_strm(play_url,
                                        sort_index,
                                        original_title=originaltitle,
                                        year=year)
                    return processed_items.set_processed(list_item)
            elif video_info.get('mediatype') == 'tvshow':
                save_tvshow_strms(video_info.get('title'),
                                video_info.get('originaltitle'),
                                video_info.get('year'),
                                video_info.get('imdbnumber'),
                                engine,
                                ts_stat=ts)
                return processed_items.set_processed(list_item)

            return False
        except requests.exceptions.ConnectionError as e:
            pass

        print('Attempt #{}'.format(n+1+1))
        sleep(5)

    return False

def schedule_add_all_from_torserver():
    from vdlib.torrspy.info import add_all_from_torserver
    if add_all_from_torserver():
        processed_items = ProcessedItems()

        if not processed_items.is_time_expired():
            log('schedule_add_all_from_torserver: skipped by time')
            return

        processed_items.time_touch()
        log('schedule_add_all_from_torserver: processing...')
        add_all_from_processed_items(processed_items)
        log('schedule_add_all_from_torserver: processed')

def add_all_from_processed_items(processed_items):
    from torrserve_stream.engine import Engine
    processed_items.load()
    engine = Engine(**_ts_settings().engine_args)
    need_update = False
    for list_item in engine.list():
        need_update |= try_append_torrent_to_media_library(list_item, engine, processed_items) # type: ignore
    processed_items.save()

    if need_update:
        from xbmc import executebuiltin
        executebuiltin('UpdateLibrary("video")')

def seek_saved_pos():
    if not settings_get_save_position():
        log('seek_saved_pos: not save position')
        return

    import xbmc
    import xbmcgui
    from vdlib.util.lang import translate_torrspy as trans

    player = xbmc.Player()
    if not player.isPlayingVideo():
        log('seek_saved_pos: not playing')
        return

    log('---TorrSpy: seek_saved_pos---')
    try:
        pos = load_pos_from_tsc_next(player.getPlayingFile())
        log('seek_saved_pos: {}'.format(pos))
        if pos:
            try:
                hours = int(pos) // 3600
                minutes = (int(pos) % 3600) // 60
                seconds = int(pos) % 60

                if hours:
                    resume_time = '{:02d}:{:02d}:{:02d}'.format(hours, minutes, seconds)
                else:
                    resume_time = '{:02d}:{:02d}'.format(minutes, seconds)

                if addon_setting('show_resume_dialog') == 'true':
                    was_playing = player.isPlaying()
                    if was_playing:
                        player.pause()

                    result = xbmcgui.Dialog().yesno(
                        addon_title(),
                        trans(32036).format(resume_time),
                        defaultbutton=xbmcgui.DLG_YESNO_YES_BTN,
                    )

                    if result:
                        player.seekTime(pos)

                    if was_playing and player.isPlayingVideo():
                        if xbmc.getCondVisibility('Player.Paused'):
                            player.pause()
                else:
                    player.seekTime(pos)

            except RuntimeError:
                log('Error seeking to saved position: {}'.format(pos))
    except Exception as e:
        log('Error in seek_saved_pos: {}'.format(str(e)))

def main():
    #Runner(sys.argv[0])
    log('---TorrSpy---')
    for i in sys.argv:
        log(i[:100] + '...' if len(i) > 100 else i)
    log('---TorrSpy---')

    def arg_exists(arg, index):
        try:
            return sys.argv.index(arg) == index
        except ValueError:
            return False

    if arg_exists('get_info', 1):
        get_info()
    elif arg_exists('save_playback_position', 1):
        save_playback_position(sys.argv[2])
    elif arg_exists('end_playback', 1):
        end_playback(sys.argv[2])
    elif arg_exists('create_playlists', 1):
        create_playlists()
    elif arg_exists('create_sources', 1):
        create_sources()
    elif arg_exists('schedule_add_all_from_torserver', 1):
        schedule_add_all_from_torserver()
    elif arg_exists('enrich_playlist', 1):
        enrich_playlist()
    elif arg_exists('seek_saved_pos', 1):
        seek_saved_pos()
    elif arg_exists('test_settings', 1):
        test_settings()
    elif arg_exists('show_overlay_on_pause', 1):
        from .overlay import show_overlay_on_pause
        show_overlay_on_pause(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else '')
    else:
        open_settings()
