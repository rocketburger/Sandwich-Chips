"""TEST ONLY, for next-episode-click.test.mjs: Cinema's real video bridge (VideoBrowser) over the real Trakt, Accounts, Lists
and Movies & TV chips in one registry, answering one JSON line {op, body} per line. Only the network is substituted (the
chips' synthetic fixtures). argv: the TMDB id Trakt states for the next episode ("same": the fixture's own, "none": no id)."""
import json
import sys
import unittest

import test_trakt


class Bridge(test_trakt.Together):
    def runTest(self):
        import cinema_video
        stated = sys.argv[1]
        _state(self.network.responses, stated)
        browser = cinema_video.VideoBrowser(self.registry, lambda kind, **payload: dict(id='a1', kind=kind))
        self.addCleanup(browser.close)
        print(json.dumps('ready'), flush=True)
        for line in sys.stdin:
            asked = json.loads(line)
            try:
                answer = dict(value=browser.request(asked['op'], asked['body']))
            except Exception as exc:
                answer = dict(error=str(exc), code=getattr(exc, 'code', type(exc).__name__))
            print(json.dumps(answer), flush=True)


def _state(value, stated):
    """Trakt's answers as the fixtures hold them, with the next episode's TMDB id replaced."""
    if isinstance(value, dict):
        following = value.get('next_episode')
        if isinstance(following, dict) and isinstance(following.get('ids'), dict) and stated != 'same':
            following['ids'].pop('tmdb', None)
            if stated != 'none':
                following['ids']['tmdb'] = int(stated)
        for inner in value.values():
            _state(inner, stated)
    elif isinstance(value, list):
        for inner in value:
            _state(inner, stated)


if __name__ == '__main__':
    sys.exit(not unittest.TextTestRunner(stream=sys.stderr).run(Bridge()).wasSuccessful())
