"""Build the OFFICIAL signed catalogue: what a new Sandwich offers in its first-run setup, and where its chips update from.

    python tools/publish_official.py --out <folder> --key-file <the official key, outside this repository> [--days 30]

It holds the chips catalogue/setup.json names (base, groups and also) and nothing else: a chip left out of that file is not
published. The same rules as publish_local.py: committed chips only, the next serial, and never other bytes for a published
version. --out is a checkout of this repository's "catalogue" branch, which Sandwich reads over https; committing and pushing
it is the publisher's own step. The list is valid for at most 30 days: publish again before then, or setup says it expired.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import build_catalogue  # noqa: E402
import publish_local  # noqa: E402


def named(setup):
    return sorted(set(setup['base'] + setup.get('also', []) + [c['id'] for g in setup['groups'] for c in g['chips']]))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', required=True)
    parser.add_argument('--key-file', required=True)
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--git', default=os.environ.get('GIT', 'git'))
    options = parser.parse_args()
    with open(os.path.join(HERE, 'catalogue', 'repository.json'), encoding='utf-8') as stream:
        repository = json.load(stream)
    path = os.path.join(HERE, 'catalogue', 'setup.json')
    with open(path, encoding='utf-8') as stream:
        setup = json.load(stream)
    public = build_catalogue.public_hex(build_catalogue.load_key(options.key_file))
    if repository['keys'] != [public]:
        sys.exit('refused: this is not the key catalogue/repository.json names')
    dirty = publish_local.uncommitted(options.git)
    if dirty:
        sys.exit('refused: chips/ has uncommitted changes; commit them first:\n' + '\n'.join(dirty))
    os.makedirs(options.out, exist_ok=True)
    build_catalogue.build(argparse.Namespace(out=os.path.abspath(options.out), repository=repository['id'], channel='stable',
                                             serial=publish_local.next_serial(options.out, 'stable'), days=options.days,
                                             key_file=options.key_file, chip=named(setup), chips_dir=None, setup=path))


if __name__ == '__main__':
    main()
