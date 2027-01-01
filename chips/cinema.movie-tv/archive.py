"""The Internet Archive as a source of openly licensed films and episodes: search, then the files of the items that fit.

What is listed, and only this:
- items whose uploader STATES a public-domain or Creative Commons licence (metadata `licenseurl`). Without one, an item is
  never listed, whatever it holds. A public-domain statement on a title released after 1989 is not taken either: such
  works do not reach the public domain by missed formalities, so the statement is far more often wrong than right;
- items that are this title: the item states its IMDb id, or its name IS the title's name (compared whole, not by
  words). A name with a different year is another film and is left out; a name with no year stays, marked "unverified";
- for an episode, files that name this season and episode, or an item named for the episode itself.

A licence is the uploader's statement. Cinema cannot verify it, and says so on every search that lists something.
Nothing else is searched here. Uploader names and addresses are never read.

Siblings (given by backend.load()): transport."""
import re
import unicodedata
import urllib.parse

LABEL = 'Internet Archive'
FIELDS = ('identifier', 'title', 'year', 'date', 'licenseurl', 'external-identifier')
ROWS = 50
MAX_ITEMS = 6                    # items whose files one search reads
MAX_FILES = 40                   # video files listed from one item
PUBLIC_DOMAIN_UNTIL = 1989
IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
LICENCE = re.compile(r'https?://(?:www\.)?creativecommons\.org/(?:(licenses)/(by(?:-nc)?(?:-sa|-nd)?)/([1-4]\.[05])|(publicdomain)/(mark|zero)/1\.0'
                     r'|(licenses)/(publicdomain))(?:/[A-Za-z/.]{0,20})?', re.I)
VIDEO = {'mp4': 'MP4', 'm4v': 'MP4', 'mkv': 'Matroska', 'webm': 'WebM', 'avi': 'AVI', 'mov': 'QuickTime', 'ogv': 'Ogg', 'mpg': 'MPEG', 'mpeg': 'MPEG'}
EXTRA = re.compile(r'(?<![a-z0-9])(?:sample|trailer|teaser|promo|preview|bonus|extras?|featurette|interview)(?![a-z0-9])', re.I)
SXE = re.compile(r'(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})(?![0-9])|(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![0-9a-z])'
                 r'|season[ ._-]*(\d{1,2})[ ._,-]*episode[ ._-]*(\d{1,3})(?![0-9])', re.I)
YEAR = re.compile(r'(?<![0-9])((?:18|19|20)\d\d)(?![0-9])')
CODES = {'http_429': 'rate_limited', 'network': 'unreachable', 'redirect': 'unreachable', 'http_500': 'unreachable', 'http_502': 'unreachable',
         'http_503': 'unreachable', 'http_504': 'unreachable'}


class SourceError(Exception):
    """rate_limited | unreachable | bad_response"""

    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


# ---- reading values (pure) ---------------------------------------------------------------------------------------------
def licence(value, year=None):
    """The licence a stated URL names, as shown to the viewer, or None when it is not one this extension lists."""
    for url in value if isinstance(value, list) else [value]:
        match = LICENCE.fullmatch(url.strip()) if isinstance(url, str) else None
        if not match:
            continue
        if match.group(1):
            return 'CC %s %s' % (match.group(2).upper(), match.group(3))
        if match.group(5) and match.group(5).lower() == 'zero':
            return 'CC0'
        if year is not None and year <= PUBLIC_DOMAIN_UNTIL:
            return 'Public domain'
    return None


def plain(name):
    """A name for comparison: no accents, case or punctuation; "&" is "and"."""
    text = unicodedata.normalize('NFKD', name or '').replace('&', ' and ')
    return ' '.join(re.findall(r'\w+', ''.join(c for c in text if not unicodedata.combining(c)).casefold().replace('_', ' ')))


def _spoken(name):
    """The shapes an item may give a name: itself, and without one year at its end."""
    text = plain(name)
    bare = re.sub(r' (?:18|19|20)\d\d$', '', text)
    return {text, bare} if bare else {text}


def same_name(item, names):
    return any(n and n in _spoken(item) for n in map(plain, names))


def stated_year(item):
    """The year the item states for the work: in its name, else its `year`, else its `date`."""
    found = YEAR.findall(item['title'])
    if found:
        return int(found[-1])
    for key in ('year', 'date'):
        match = YEAR.search(str(item.get(key) or ''))
        if match:
            return int(match.group(1))
    return None


def imdb_ids(value):
    out = set()
    for entry in value if isinstance(value, list) else [value]:
        match = re.fullmatch(r'urn:imdb:(tt[0-9]{5,10})', entry.strip()) if isinstance(entry, str) else None
        if match:
            out.add(match.group(1))
    return out


def episode_of(text):
    """(season, episode) a name states, or None."""
    match = SXE.search(text or '')
    if not match:
        return None
    season, episode = next((a, b) for a, b in ((match.group(i), match.group(i + 1)) for i in (1, 3, 5)) if a)
    return int(season), int(episode)


def seconds(value):
    """A file's stated length in seconds ("5760.1" or "1:36:00"), or None."""
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]+)?|(?:[0-9]{1,3}:){1,2}[0-9]{2}', value.strip()):
        return None
    total = 0.0
    for part in value.strip().split(':'):
        total = total * 60 + float(part)
    return total or None


def quality(width, height):
    """By the larger side of the frame too, so a wide film (1920x800) is not called 720p."""
    number = lambda v: int(v) if isinstance(v, (str, int)) and str(v).isdigit() else 0
    w, h = number(width), number(height)
    if not (w or h):
        return 'unknown'
    for name, wide, high in (('2160p', 3000, 1600), ('1080p', 1800, 900), ('720p', 1200, 650)):
        if w >= wide or h >= high:
            return name
    return '480p'


def _quoted(name):
    return ' '.join(re.findall(r"[\w']+", name))


def query(wanted):
    """The search for a film ({names, imdb}) or an episode ({names, season, episode}): licensed films and videos only."""
    names = ' OR '.join('title:("%s")' % q for q in dict.fromkeys(_quoted(n) for n in wanted['names']) if q)
    if wanted.get('imdb'):
        names = 'external-identifier:"urn:imdb:%s"%s' % (wanted['imdb'], ' OR ' + names if names else '')
    return 'mediatype:movies AND licenseurl:* AND (%s)' % names


# ---- the reader ----------------------------------------------------------------------------------------------------------
class Archive(object):
    label = LABEL

    def __init__(self, transport_):
        self.net = transport_

    def _get(self, path, params, timeout):
        try:
            return self.net.get('archive', path, params=params, timeout=timeout)
        except transport.TransportError as exc:
            raise SourceError(CODES.get(exc.code, 'bad_response'))

    def items(self, wanted, timeout):
        """The items that fit, best first, at most MAX_ITEMS: [{identifier, title, licence, state}]. state: "named" or
        "unverified" (its name fits but it states no year, so it could be another work of the same name)."""
        params = [('q', query(wanted))] + [('fl[]', f) for f in FIELDS] + [('sort[]', 'downloads desc'), ('rows', ROWS), ('page', 1), ('output', 'json')]
        answer = self._get('advancedsearch.php', params, timeout)
        response = answer.get('response') if isinstance(answer.get('response'), dict) else {}
        if not isinstance(response.get('docs'), list):
            raise SourceError('bad_response')
        out, seen = [], set()
        for doc in response['docs']:
            if not isinstance(doc, dict) or not isinstance(doc.get('identifier'), str) or not IDENTIFIER.fullmatch(doc['identifier']) or doc['identifier'] in seen:
                continue
            name = doc['title'][0] if isinstance(doc.get('title'), list) and doc['title'] else doc.get('title')
            if not isinstance(name, str) or not name.strip():
                continue
            item = dict(doc, title=' '.join(name.split())[:200])
            stated = licence(item.get('licenseurl'), wanted.get('year'))
            state = self._fits(item, wanted) if stated else None
            if state:
                seen.add(item['identifier'])
                out.append(dict(identifier=item['identifier'], title=item['title'], licence=stated, state=state))
        out.sort(key=lambda i: i['state'] != 'named')          # the index's order is kept within each
        return out[:MAX_ITEMS]

    @staticmethod
    def _fits(item, wanted):
        if wanted.get('season') is not None:
            return Archive._fits_episode(item, wanted)
        stated = imdb_ids(item.get('external-identifier'))
        if wanted.get('imdb') and stated:
            return 'named' if wanted['imdb'] in stated else None          # it says which film it is: that decides
        if not same_name(item['title'], wanted['names']):
            return None
        year = stated_year(item)
        if year is None or wanted.get('year') is None:
            return 'unverified'
        return 'named' if abs(year - wanted['year']) <= 1 else None

    @staticmethod
    def _fits_episode(item, wanted):
        """An item of the show: its name starts with the show's, and names this episode, no episode, or its title."""
        spoken = plain(item['title'])
        show = next((n for n in map(plain, wanted['names']) if n and (spoken == n or spoken.startswith(n + ' '))), None)
        if show is None:
            return None
        at = episode_of(item['title'])
        if at is not None:
            return 'named' if at == (wanted['season'], wanted['episode']) else None
        rest = re.sub(r'^(?:(?:18|19|20)\d\d )?', '', spoken[len(show):].strip())
        if wanted.get('title') and rest == plain(wanted['title']):
            return 'named'
        # The show itself, or a season of it: its files say which episode each one is.
        if not rest or re.fullmatch(r'(?:(?:the )?complete(?: series)?|season \d{1,2}|series \d{1,2}|s\d{1,2}|(?:18|19|20)\d\d)(?: .{0,40})?', rest):
            return 'holds'
        return None

    def files(self, item, wanted, timeout):
        """The item's playable files of this title, as source records."""
        answer = self._get('metadata/' + item['identifier'], [], timeout)
        if answer.get('is_dark') is True or not isinstance(answer.get('files'), list):
            raise SourceError('bad_response')
        videos, originals = [], set()
        for raw in answer['files']:
            found = self._video(raw)
            if found is None:
                continue
            runtime = wanted.get('runtime')
            if runtime and found['seconds'] and found['seconds'] < runtime * 60 * 0.6:
                continue                                          # a clip, a reel or an extra, not the whole work
            videos.append(found)
            originals.add(found['of'])
        if wanted.get('season') is not None and item['state'] == 'holds':
            videos = [v for v in videos if episode_of(v['name']) == (wanted['season'], wanted['episode'])]
            state = 'named'
        else:
            # Several different uploads in one item: which of them is the work is not stated, so none is claimed.
            state = 'named' if item['state'] == 'named' and len(originals) == 1 else 'unverified'
        return [self._record(item, v, state) for v in videos[:MAX_FILES]]

    @staticmethod
    def _video(raw):
        name = raw.get('name') if isinstance(raw, dict) else None
        if not isinstance(name, str) or not 0 < len(name) <= 400 or any(ord(c) < 32 for c in name) or '..' in name.split('/'):
            return None
        extension = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        size = int(raw['size']) if isinstance(raw.get('size'), str) and raw['size'].isdigit() else None
        if extension not in VIDEO or not size or str(raw.get('private')).lower() == 'true' or EXTRA.search(name.rsplit('/', 1)[-1]):
            return None
        original = raw.get('source') == 'original'
        return dict(name=name, size=size, container=VIDEO[extension], original=original, quality=quality(raw.get('width'), raw.get('height')),
                    of=name if original or not isinstance(raw.get('original'), str) else raw['original'], seconds=seconds(raw.get('length')),
                    tags=['avc'] if str(raw.get('format') or '').lower().startswith('h.264') else [])

    @staticmethod
    def _record(item, video, state):
        path = '/'.join(urllib.parse.quote(part, safe="!$'()*,;=@&+-._~") for part in video['name'].split('/'))
        return dict(url='https://archive.org/download/%s/%s' % (item['identifier'], path), file=video['name'].rsplit('/', 1)[-1], item=item['title'],
                    licence=item['licence'], state=state, size=video['size'], quality=video['quality'], container=video['container'],
                    original=video['original'], tags=video['tags'])
