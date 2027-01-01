"""The viewer's own video files as a source: the folders they allowed in Cinema's Settings (Chips, Your video folders).

Core holds the folders and reads the files (cinema.media-library/1). This file sees a token, the path INSIDE a folder and a
size, and decides only which title a name says the file is:
- TMDB's number in the file's or a folder's name ("{tmdb-9900001}", "[tmdbid=9900001]"): exactly that title. The one nearest
  the file counts, and a file that names another title's number is never offered, whatever the rest of its name says. The
  number does not say film or show, so the file does: a name with a season and an episode is an episode, any other a film;
- else the title's whole name with its year: that title;
- else the title's whole name and no year: offered as "unverified", since another work can have the same name.
An episode must also name exactly this season and episode, in TMDB's numbering. A name is never an address: nothing is ever
fetched because of one.

Siblings (given by backend.load()): archive (how a name is compared and an episode's number read)."""
import re

LABEL = 'Your video folders'
CONTRACT = ('cinema.media-library', 1, 'cinema')
MAX_PAGES, MAX_ROWS = 60, 40
TAG = re.compile(r'[\[{(]\s*tmdb(?:id)?\s*[-=:]\s*([0-9]{1,10})\s*[\]})]', re.I)
QUALITY = (('2160p', re.compile(r'(?<![a-z0-9])(?:2160p|4k|uhd)(?![a-z0-9])', re.I)), ('1080p', re.compile(r'(?<![a-z0-9])1080[pi](?![a-z0-9])', re.I)),
           ('720p', re.compile(r'(?<![a-z0-9])720p(?![a-z0-9])', re.I)), ('480p', re.compile(r'(?<![a-z0-9])(?:480p|576p|dvdrip)(?![a-z0-9])', re.I)))
TAGS = (('hevc', re.compile(r'(?<![a-z0-9])(?:hevc|[xh][ .]?265)(?![a-z0-9])', re.I)), ('avc', re.compile(r'(?<![a-z0-9])(?:avc|[xh][ .]?264)(?![a-z0-9])', re.I)),
        ('av1', re.compile(r'(?<![a-z0-9])av1(?![a-z0-9])', re.I)), ('hdr', re.compile(r'(?<![a-z0-9])hdr(?:10\+?)?(?![a-z0-9])', re.I)),
        ('remux', re.compile(r'(?<![a-z0-9])remux(?![a-z0-9])', re.I)))
MEDIA = {'mkv': 'Matroska', 'webm': 'WebM', 'mp4': 'MP4', 'm4v': 'MP4', 'mov': 'QuickTime', 'avi': 'AVI', 'mpg': 'MPEG', 'mpeg': 'MPEG', 'ts': 'MPEG-TS',
         'm2ts': 'MPEG-TS', 'ogv': 'Ogg', 'wmv': 'Windows Media'}
MESSAGES = dict(
    none_allowed='To play videos you own, allow their folder in Settings, Chips, Your video folders.',
    nothing='No file in your video folders is named as this title. The surest name has TMDB\'s number in it: {tmdb-%d}.',
    partial='A part of your video folders could not be read (a limit, or a drive that is not connected), so a file may be missing here.',
    not_playable='This version of Cinema\'s player cannot play your own files yet.')


def tagged(path):
    """TMDB's number as the name nearest the file states it, or None."""
    for part in reversed(path.split('/')):
        found = TAG.findall(part)
        if found:
            return int(found[-1])
    return None


def _names_work(text, names, year):
    """How a piece of a name states this work: "named" (whole name and its year), "unverified" (whole name, no year), "other"
    (whole name and another year), or None (not its name)."""
    text = TAG.sub(' ', text)
    wanted, best = {archive.plain(n) for n in names} - {''}, None
    for match in archive.YEAR.finditer(text):
        if archive.plain(text[:match.start()]) in wanted:
            if year is not None and int(match.group(1)) == year:
                return 'named'
            best = 'other'
    # A title may itself end in a year; the whole text is compared too.
    return 'unverified' if archive.plain(text) in wanted else best


def fits(path, wanted):
    """"named", "unverified" or None for one file. wanted: {tmdb, names, year, season?, episode?}."""
    parts = path.split('/')
    stem = parts[-1].rpartition('.')[0]
    at, episode = archive.episode_of(stem), wanted.get('season') is not None
    if (at is not None) != episode or (episode and at != (wanted['season'], wanted['episode'])):
        return None
    extra = archive.EXTRA.search(TAG.sub(' ', stem))
    if extra and not any(extra.group(0).lower() in n.lower() for n in wanted['names']):
        return None                                   # a trailer, a sample or a bonus beside the film
    number = tagged(path)
    if number is not None:
        return 'named' if number == wanted['tmdb'] else None
    if not episode:
        return _first(_names_work(text, wanted['names'], wanted['year']) for text in [stem] + parts[-2:-1])
    before = stem[:archive.SXE.search(stem).start()]
    own = _names_work(before, wanted['names'], wanted['year'])
    if archive.plain(before) and own in (None, 'other'):
        return None                                   # the file names another show than its folder might
    folders = [_names_work(text, wanted['names'], wanted['year']) for text in reversed(parts[:-1])]
    nearest = next((f for f in folders if f), None)
    return None if nearest == 'other' else _first([own, nearest])


def _first(found):
    found = [f for f in found if f]
    return None if not found or 'other' in found and 'named' not in found else 'named' if 'named' in found else 'unverified'


class Library(object):
    label = LABEL

    def __init__(self, service):
        """service(): core's cinema.media-library handle, or None on a Cinema without one."""
        self.service = service

    @staticmethod
    def _value(answer):
        return answer.get('value') if isinstance(answer, dict) and answer.get('state') == 'ok' else None

    def files(self, wanted, cancelled=lambda: False):
        """(records, message or None). Never raises: whatever cannot be read is said, and the other sources go on."""
        try:
            service = self.service()
            about = self._value(service.describe({})) if service is not None else None
            if about is None:
                return [], None                       # an older Cinema: it has no such folders to speak of
            if not about['folders']:
                return [], MESSAGES['none_allowed']
            if not about['playable']:
                return [], MESSAGES['not_playable']
            out, partial = [], False
            for folder in about['folders']:
                start = 0
                for _ in range(MAX_PAGES):
                    page = None if cancelled() else self._value(service.files(dict(folder=folder['folder'], start=start)))
                    if page is None:
                        partial = True
                        break
                    partial = partial or not page['complete']
                    out += [self._record(folder['label'], f, state) for f in page['files'] for state in [fits(f['path'], wanted)] if state]
                    start = page['next']
                    if start is None:
                        break
                else:
                    partial = True
        except Exception:
            return [], MESSAGES['partial']
        out.sort(key=lambda r: r['state'] != 'named')
        return out[:MAX_ROWS], MESSAGES['partial'] if partial else None if out else MESSAGES['nothing'] % wanted['tmdb']

    @staticmethod
    def _record(folder, found, state):
        name = found['path'].rsplit('/', 1)[-1]
        return dict(token=found['file'], file=name, folder=folder, size=found['size'], state=state, container=MEDIA.get(name.rpartition('.')[2].lower(), 'Video'),
                    quality=next((q for q, rule in QUALITY if rule.search(name)), 'unknown'), tags=[t for t, rule in TAGS if rule.search(name)])
