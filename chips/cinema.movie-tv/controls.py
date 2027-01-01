"""The Movies & TV extension's declared source controls, and how they are applied (filter, then sort). Pure.

Each control is declared ONCE here: backend.py publishes them in the descriptor (per-search values from Cinema's source
chooser), and manifest.json declares the same keys as preferences (the saved defaults in Settings); a test checks that
the two agree."""

QUALITY_ORDER = ['480p', '720p', '1080p', '2160p']
CONTROLS = [
    dict(key='source_library', kind='choice', label='Your video folders', choices=['on', 'off'], default='on', labels=dict(on='On', off='Off'),
         help='List the files of this title in the folders you allow in Settings, Chips, Your video folders.', group='Where to search'),
    dict(key='source_archive', kind='choice', label='Internet Archive', choices=['on', 'off'], default='on', labels=dict(on='On', off='Off'),
         help='Search the Internet Archive for copies whose uploader states a public-domain or Creative Commons licence.', group='Where to search'),
    dict(key='timeout', kind='choice', label='Search time limit', choices=[10, 20, 30], default=20,
         labels={'10': '10 seconds', '20': '20 seconds', '30': '30 seconds'}, group='Where to search'),
    dict(key='quality_max', kind='choice', label='Highest quality', choices=['2160p', '1080p', '720p', '480p'], default='2160p',
         help='Leave out sources above this resolution.', group='Picture'),
    dict(key='quality_min', kind='choice', label='Lowest quality', choices=['480p', '720p', '1080p', '2160p'], default='480p',
         help='Leave out sources below this resolution (sources of unknown resolution are kept).', group='Picture'),
    dict(key='size_max_gb', kind='choice', label='Largest size', choices=[0, 1, 2, 4, 8, 16], default=0,
         labels={'0': 'No limit', '1': '1 GB', '2': '2 GB', '4': '4 GB', '8': '8 GB', '16': '16 GB'}, group='Picture'),
    dict(key='copies', kind='choice', label='Copies', choices=['all', 'original'], default='all',
         labels=dict(all='All copies', original='Uploaded files only'),
         help='The Internet Archive also makes its own converted copies of an uploaded file.', group='Picture'),
    dict(key='sort', kind='choice', label='Sort by', choices=['quality', 'size_small', 'size_large'], default='quality',
         labels=dict(quality='Quality, then size', size_small='Smallest first', size_large='Largest first'), group='Order'),
]
LANGUAGES = ['en-US', 'en-GB', 'de-DE', 'es-ES', 'fr-FR', 'it-IT', 'ja-JP', 'ko-KR', 'nl-NL', 'pl-PL', 'pt-BR']
# Preferences that are not source controls: Settings shows them, a source search never does.
DISPLAY = [
    dict(key='anime_as', kind='choice', label='Anime opened here', choices=['anime', 'here'], default='anime',
         labels=dict(anime='Report as anime', here='Report as a movie or TV show'),
         help='Where anime you finish in Movies & TV is reported: to the tracker you chose for anime, or to the one you chose for movies and TV shows. As anime, an episode whose exact anime entry is not known is not reported.'),
    dict(key='language', kind='choice', label='Language', choices=LANGUAGES, default='en-US',
         labels={'en-US': 'English (US)', 'en-GB': 'English (UK)', 'de-DE': 'German', 'es-ES': 'Spanish', 'fr-FR': 'French', 'it-IT': 'Italian',
                 'ja-JP': 'Japanese', 'ko-KR': 'Korean', 'nl-NL': 'Dutch', 'pl-PL': 'Polish', 'pt-BR': 'Portuguese (Brazil)'},
         help='The language of titles, descriptions and episode names, where TMDB has them in it.'),
]
PERSISTENT = CONTROLS + DISPLAY


def _valid(control, value):
    return value in control['choices'] and type(value) is type(control['default'])


def display(stored, key):
    control = next(c for c in DISPLAY if c['key'] == key)
    saved = stored.get(key) if isinstance(stored, dict) else None
    return saved if _valid(control, saved) else control['default']


def effective(stored, per_call):
    """The values in force: each control's default, then the stored preference (if valid), then this call's value."""
    out = {}
    for control in CONTROLS:
        saved = stored.get(control['key']) if isinstance(stored, dict) else None
        out[control['key']] = saved if _valid(control, saved) else control['default']
        if control['key'] in (per_call or {}):
            out[control['key']] = per_call[control['key']]
    return out


def _rank(quality):
    return QUALITY_ORDER.index(quality) if quality in QUALITY_ORDER else None


def rejections(row, values):
    """The keys of EVERY control in force that leaves this source out (empty: it is kept)."""
    out, rank = [], _rank(row['quality'])
    if rank is not None and rank > QUALITY_ORDER.index(values['quality_max']):
        out.append('quality_max')
    if rank is not None and rank < QUALITY_ORDER.index(values['quality_min']):
        out.append('quality_min')
    if values['size_max_gb'] and row['size'] and row['size'] > values['size_max_gb'] * 1024 ** 3:
        out.append('size_max_gb')
    if values['copies'] == 'original' and not row['_original']:
        out.append('copies')
    return out


def said(key, values):
    """A control and its value in force as the chooser names them, e.g. 'Copies: Uploaded files only'."""
    control = next(c for c in CONTROLS if c['key'] == key)
    return '%s: %s' % (control['label'], (control.get('labels') or {}).get(str(values[key]), values[key]))


def left_out(rows, values):
    """{control key: how many of rows it leaves out}, in the controls' declared order."""
    counts = {}
    for row in rows:
        for key in rejections(row, values):
            counts[key] = counts.get(key, 0) + 1
    return {c['key']: counts[c['key']] for c in CONTROLS if c['key'] in counts}


def order(rows, values):
    """Sorted per the controls, sources that do not name this title after all others, the viewer's own files before
    any other; ties keep the order they were found in."""
    size = lambda r: r['size'] if r['size'] is not None else (1 << 62 if values['sort'] == 'size_small' else 0)
    if values['sort'] == 'size_small':
        primary = lambda r: (size(r),)
    elif values['sort'] == 'size_large':
        primary = lambda r: (-size(r),)
    else:
        primary = lambda r: (-(_rank(r['quality']) if _rank(r['quality']) is not None else -1), -size(r))
    return sorted(rows, key=lambda r: (r['identity']['state'] == 'unverified', r['origin'] != 'library') + primary(r))
