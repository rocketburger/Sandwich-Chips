"""Publish this repository's chips to a LOCAL signed catalogue folder a Sandwich profile trusts (2026-11-24).

    python tools/publish_local.py --out <catalogue folder> --key-file <key outside this repository>
                                  [--repository sandwich.local] [--channel stable] [--days 28]

What it does, in order:
- refuses while chips/ has uncommitted changes (a catalogue says what was committed, as an alpha build does);
- takes the next serial after the one already in --out (1 for a new folder);
- builds every chip with tools/build_catalogue.py: deterministic artifacts, one signed index. A chip whose version is
  already published with other bytes stops the build: a changed chip needs a new version.

A profile trusts the folder once (Settings > Extensions > Chips > Repositories > Add a repository: the folder, then
its key fingerprint, which this prints). From then on Sandwich checks it about once a minute and offers what is newer,
or applies it at once when that repository is set to apply updates automatically.

The key: make a throwaway one once with  python tools/build_catalogue.py --new-test-key <path outside this repository>.
The index is valid for --days (at most 30): publish again before then, or the profile says the list has expired.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import build_catalogue  # noqa: E402


def uncommitted(git):
    out = subprocess.run([git, '-c', 'safe.directory=*', '-C', HERE, 'status', '--porcelain', '--', 'chips'],
                         capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line.strip()]


def next_serial(out, channel):
    path = os.path.join(out, 'index-%s.json' % channel)
    if not os.path.isfile(path):
        return 1
    with open(path, encoding='utf-8') as stream:
        return int(json.load(stream).get('serial', 0)) + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', required=True)
    parser.add_argument('--key-file', required=True)
    parser.add_argument('--repository', default='sandwich.local')
    parser.add_argument('--channel', default='stable', choices=('stable', 'preview'))
    parser.add_argument('--days', type=int, default=28)
    parser.add_argument('--git', default=os.environ.get('GIT', 'git'), help='git executable (default: $GIT or git)')
    options = parser.parse_args()
    dirty = uncommitted(options.git)
    if dirty:
        sys.exit('refused: chips/ has uncommitted changes; commit them first:\n' + '\n'.join(dirty))
    os.makedirs(options.out, exist_ok=True)
    build = argparse.Namespace(out=os.path.abspath(options.out), repository=options.repository, channel=options.channel,
                               serial=next_serial(options.out, options.channel), days=options.days, key_file=options.key_file,
                               chip=None, chips_dir=None)
    build_catalogue.build(build)
    public = build_catalogue.public_hex(build_catalogue.load_key(options.key_file))
    print(json.dumps(dict(folder=build.out, repository=options.repository, serial=build.serial, fingerprint=fingerprint(public))))


def fingerprint(public_hex):
    """The fingerprint Sandwich shows for a key, to compare when trusting the folder (the same rule as core's
    cinema_chips.fingerprint: the first 16 bytes of SHA-256 of the raw key, in groups of four)."""
    digest = hashlib.sha256(bytes.fromhex(public_hex)).hexdigest()[:32]
    return ' '.join(digest[i:i + 4] for i in range(0, 32, 4))


if __name__ == '__main__':
    main()
