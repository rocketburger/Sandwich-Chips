"""The TMDB connection already set up in Cinema's TMDB metadata extension, used when this extension has no token of its own.

It is asked through core's cinema.metadata-catalog/1, which this extension declares in its manifest: six typed reads (search,
a fixed list, the title of an id, a collection, a title, a season). The metadata extension keeps its key, builds and sends every
request; this one names no address and learns no key. Its plain facts are put back into the shape TMDB lists them in, so
catalog.py checks and reads them exactly as it does its own connection's answers."""
CONTRACT = ('cinema.metadata-catalog', 1, 'cinema-metadata-catalog')
# An answer's code -> catalog.CatalogError's
CODES = dict(no_record='not_found', not_connected='shared_refused', unconfigured='not_connected', not_supported='not_connected', rate_limited='rate_limited',
             network='unreachable', timed_out='unreachable', withdrawn='unreachable', busy='rate_limited')


class SharedError(Exception):
    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


def _title(entry):
    movie = entry['media_type'] == 'movie'
    out = dict(id=entry['tmdb'], media_type='movie' if movie else 'tv', overview=entry.get('overview'), poster_path=entry.get('poster'),
               backdrop_path=entry.get('backdrop'), vote_average=entry.get('score'), vote_count=entry.get('votes'))
    names = ('title', 'original_title', 'release_date') if movie else ('name', 'original_name', 'first_air_date')
    out.update(zip(names, (entry['title'], entry.get('original_title'), entry.get('date'))))
    return out


def _spot(entry):
    return dict(season_number=entry['season'], episode_number=entry['number']) if entry else None


def _page(value, asked):
    following = value.get('next')
    return dict(results=[_title(t) for t in value['titles']], total_pages=following or asked['page'])


def _found(value, asked):
    titles = [_title(t) for t in value['titles']]
    return dict(movie_results=[t for t in titles if t['media_type'] == 'movie'], tv_results=[t for t in titles if t['media_type'] == 'tv'])


def _whole(value, asked):
    out = _title(value['title'])
    named = lambda key: [dict(name=n) for n in value.get(key) or []]
    out.update(status=value.get('status'), genres=named('genres'), original_language=value.get('original_language'), origin_country=value.get('countries'), animation=value.get('animation'))
    if asked['media_type'] == 'movie':
        return dict(out, imdb_id=value.get('imdb'), runtime=value.get('runtime'), production_companies=named('studios'),
                    belongs_to_collection=dict(id=value['collection']) if value.get('collection') else None)
    return dict(out, external_ids=dict(imdb_id=value.get('imdb'), tvdb_id=value.get('tvdb')), networks=named('studios'),
                episode_run_time=[value['runtime']] if value.get('runtime') else [], last_episode_to_air=_spot(value.get('last_episode')),
                next_episode_to_air=_spot(value.get('next_episode')),
                seasons=[dict(season_number=s['number'], id=s['tmdb'], name=s.get('name'), episode_count=s.get('episodes'), air_date=s.get('date'),
                              overview=s.get('overview'), poster_path=s.get('poster')) for s in value.get('seasons') or []])


def _season(value, asked):
    return dict(episodes=[dict(episode_number=e['number'], season_number=asked['season'], id=e['tmdb'], name=e.get('name'), air_date=e.get('date'),
                               overview=e.get('overview'), still_path=e.get('still'), runtime=e.get('runtime')) for e in value['episodes']])


def _parts(value, asked):
    return dict(parts=[_title(t) for t in value['titles']])


SHAPES = dict(search=_page, list=_page, find=_found, collection=_parts, title=_whole, season=_season)


class Shared(object):
    def __init__(self, service):
        """service(): core's catalogue service now, or None when this Cinema has none."""
        self.service = service

    def state(self):
        """ready | unconfigured | disabled | absent"""
        try:
            service = self.service()
            stated = service.describe().get('state') if service is not None else None
        except Exception:
            stated = None
        return stated if stated in ('ready', 'unconfigured', 'disabled') else 'absent'

    def read(self, name, asked):
        """One read's answer in TMDB's own shape. Raises SharedError(a catalog.CatalogError code)."""
        try:
            service = self.service()
            if service is None:
                raise SharedError('not_connected')
            answer = getattr(service, name)(dict(asked))
            if answer.get('state') == 'ok':
                return SHAPES[name](answer['value'], asked)
        except SharedError:
            raise
        except Exception:                    # the service went while it was asked, or its answer has another shape
            raise SharedError('unreachable' if self.state() != 'ready' else 'bad_response')
        raise SharedError(CODES.get(answer.get('code'), 'bad_response'))
