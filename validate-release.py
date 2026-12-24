#!/usr/bin/env python3
"""Guard what a crossbins release may contain.

A tool marked `frozen_release` in binaries.json is carried over byte for byte from that
crossbins release. The release's own manifest, checked in as baseline/<release>.manifest.json,
is the only source of the expected names, versions, platforms and hashes: staging, the lock,
the output files and the generated manifest are all checked against it.
"""
import argparse
import copy
import hashlib
import json
import os
import shutil
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CROSSBINS = 'https://github.com/bearlyai/crossbins'
# The release desktops read today, and the rollback target. A release may contain exactly
# its tools in the same order.
PRODUCTION_BASELINE = '2026-11-14-driver-3'
FROZEN_SOURCE = '2026-09-21'
# Accepting a release as a frozen source is a reviewed change: pin its manifest file here.
LEGACY_BASE = '2026-12-21-driver-4-b'
LEGACY_TAG = '2027-01-05-legacy-1'
SIGNED_MAC = '09e82ef40856d312c9e1c6cd0530ec27cb89d332c4078b439c1b9f0fb8d3c0af'
SIGNED_FILE = 'signed-0.28.2-bearly.1.tar.gz'
SIGNED_SOURCE = f'{CROSSBINS}/actions/runs/51594815722/artifacts/17771452354'
BASELINE_SHA256 = {
    LEGACY_BASE: '80579ef9a142463cd4e798aeb6729daa6d11dc7e4b77aba492e592d367bb3710',
    PRODUCTION_BASELINE: 'b6677082c1c18234ba48201cedd45afce583e01bb89685c4eac36ba9858feb8c',
    '2026-09-21': '7f01948cb77b36bfce9a6da3a284f53aeca9eead065b1153ff82df69b9adb3de',
}
# Ordinary releases keep the old channels frozen. The single legacy rollout below pins every file.
LEGACY_CHANNELS = {
    'cua-driver': ('trycua/cua', 'cua-driver-rs-v0.28.2'),
    'cua-driver-uia': ('trycua/cua', 'cua-driver-rs-v0.28.2'),
}
TOOL_UPDATES = {
    'uv': ('astral-sh/uv', '0.13.15'),
    'bun': ('oven-sh/bun', 'bun-v1.4.5'),
}
NEW_CHANNELS = {
    'computer-use-driver': ('bearlyai/cua', 'cua-driver-rs-v0.34.1-bearly.4'),
    'computer-use-driver-uia': ('bearlyai/cua', 'cua-driver-rs-v0.34.1-bearly.4'),
}


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def project_url(config):
    repo = os.environ.get('GITHUB_REPOSITORY')
    return f'https://github.com/{repo}' if repo else config['project_url']


def load_baseline(release, root=ROOT):
    if release not in BASELINE_SHA256:
        raise ValueError(f'{release} is not an accepted frozen release')
    path = root / 'baseline' / f'{release}.manifest.json'
    if not path.is_file():
        raise ValueError(f'baseline/{path.name} is missing')
    if digest(path) != BASELINE_SHA256[release]:
        raise ValueError(f'baseline/{path.name} differs from its pinned hash')
    return json.loads(path.read_text())


def baselines_for(config, root=ROOT):
    releases = {PRODUCTION_BASELINE} | {tool['frozen_release'] for tool in config['tools'] if tool.get('frozen_release')}
    return {release: load_baseline(release, root) for release in sorted(releases)}


def baseline_tool(baselines, release, name):
    if release not in baselines:
        raise ValueError(f'{name} names unknown frozen release {release}')
    matches = [tool for tool in baselines[release]['tools'] if tool['name'] == name]
    if len(matches) != 1:
        raise ValueError(f'{name} is not in frozen release {release}')
    return matches[0]


def frozen_lock_entry(tool, baseline_entry):
    """The lock entry of a frozen tool, derived only from its release's manifest."""
    name, version, release = tool['name'], baseline_entry['version'], tool['frozen_release']
    base = f'{CROSSBINS}/releases/download/{release}'
    assets = []
    for asset in baseline_entry['assets']:
        # Both names exist in the release: <tool>-<platform> and <tool>-<version>-<platform>.
        alias = asset['url'].rsplit('/', 1)[1]
        prefix = f"{name}-{asset['name']}"
        if not alias.startswith(prefix) or alias[len(prefix):] not in ('', '.exe', '.tar.gz'):
            raise ValueError(f'unexpected asset name {alias} in {release}')
        normalized = f'{name}-{version}-{alias[len(name) + 1:]}'
        assets.append({
            'upstream': normalized, 'download_url': f'{base}/{normalized}',
            'normalized': normalized, 'frozen_alias': alias,
            'os': asset['os'], 'arch': asset['arch'], 'variant': asset['variant'],
            'source_sha256': asset['sha256'], 'sha256': asset['sha256'],
        })
    return {'name': name, 'version': version, 'tag': tool.get('release_tag') or release,
            'frozen_release': release, 'assets': assets}


def frozen_entries(config, baselines):
    return {tool['name']: frozen_lock_entry(tool, baseline_tool(baselines, tool['frozen_release'], tool['name']))
            for tool in config['tools'] if tool.get('frozen_release')}


def allowed_tools(baselines):
    return [tool['name'] for tool in baselines[PRODUCTION_BASELINE]['tools']]


def validate_config(config, baselines):
    names = [tool['name'] for tool in config['tools']]
    if names != allowed_tools(baselines):
        raise ValueError(f'binaries.json must list exactly {allowed_tools(baselines)}, got {names}')
    tools = {tool['name']: tool for tool in config['tools']}
    for name, (repo, tag) in {**LEGACY_CHANNELS, **NEW_CHANNELS, **TOOL_UPDATES}.items():
        tool = tools[name]
        if tool.get('repo') != repo or tool.get('release_tag') != tag:
            raise ValueError(f'{name} must remain pinned to {repo}@{tag}')
        if tool.get('release_tag_pattern') or tool.get('include_prereleases'):
            raise ValueError(f'{name} cannot use automatic release discovery')
    for name, tool in tools.items():
        if name in NEW_CHANNELS or name in TOOL_UPDATES:
            if 'frozen_release' in tool:
                raise ValueError(f'{name} must use the pinned build')
        elif tool.get('frozen_release') != FROZEN_SOURCE:
            raise ValueError(f'{name} must stay frozen to {FROZEN_SOURCE}')


def check_update(entry, production, base=None):
    name = entry['name']
    repo, tag = TOOL_UPDATES[name]
    version = tag.removeprefix('bun-v')
    if entry['version'] != version or (base is None and entry['tag'] != tag):
        raise ValueError(f'{name} does not match its exact pin')
    # Match every published platform and alias, including musl and .exe suffixes.
    def key(asset):
        return asset['os'], asset['arch'], asset['variant']
    expected = {key(a): a for a in production['assets']}
    for asset in entry['assets']:
        prior = expected.pop(key(asset), None)
        if not prior:
            raise ValueError(f'{name} unexpected or duplicate platform')
        alias = prior['url'].rsplit('/', 1)[1]
        if base is None:
            filename = f"{name}-{version}-{alias[len(name)+1:]}"
            url = f"https://github.com/{repo}/releases/download/{tag}/{asset['upstream']}"
            if asset['normalized'] != filename or asset['download_url'] != url:
                raise ValueError(f'{name} lock filename or source URL differs')
        elif asset['name'] != prior['name'] or asset['url'] != f'{base}/{alias}':
            raise ValueError(f'{name} manifest alias differs')
    if expected:
        raise ValueError(f'{name} missing platforms')


def validate_lock(config, lock, frozen, baselines):
    names = [tool['name'] for tool in config['tools']]
    if [entry['name'] for entry in lock['tools']] != names:
        raise ValueError('lock must list exactly the configured tools, in order')
    for entry in lock['tools']:
        name = entry['name']
        if name in frozen and entry != frozen[name]:
            raise ValueError(f'{name} lock differs from frozen release {frozen[name]["frozen_release"]}')
        if name in TOOL_UPDATES:
            check_update(entry, baseline_tool(baselines, PRODUCTION_BASELINE, name))
        channel = {**LEGACY_CHANNELS, **NEW_CHANNELS}.get(name)
        if channel is None:
            continue
        tag = channel[1]
        if entry['tag'] != tag or entry['version'] != tag[len('cua-driver-rs-v'):]:
            raise ValueError(f'{name} lock does not match its exact pin')
        platforms = {(asset['os'], asset['arch'], asset['variant']) for asset in entry['assets']}
        expected = {('windows', 'x86_64', ''), ('windows', 'aarch64', '')}
        if not name.endswith('-uia'):
            expected |= {('darwin', 'universal', ''), ('linux', 'x86_64', ''), ('linux', 'aarch64', '')}
        if platforms != expected or len(entry['assets']) != len(expected):
            raise ValueError(f'{name} has an incomplete or unexpected platform set')


def validate_outputs(output, frozen):
    for entry in frozen.values():
        for asset in entry['assets']:
            source = entry.get('frozen_release') or asset['download_url']
            for filename in (asset['normalized'], asset['frozen_alias']):
                path = output / filename
                if not path.is_file():
                    raise ValueError(f'{filename} from {source} is missing from output')
                if digest(path) != asset['sha256']:
                    raise ValueError(f'{filename} differs from the bytes in {source}')


def validate_manifest(manifest, config, baselines):
    """A frozen tool's entry equals its release's entry; only each URL's release path differs."""
    production = baselines[PRODUCTION_BASELINE]
    if set(manifest) != set(production) or manifest['platform_map'] != production['platform_map']:
        raise ValueError('manifest fields or platform map differ from the baseline')
    base = f"{project_url(config)}/releases/download/{manifest['release_tag']}"
    if manifest['download_base'] != base:
        raise ValueError(f'manifest download_base must be {base}')
    names = [tool['name'] for tool in manifest['tools']]
    if names != allowed_tools(baselines):
        raise ValueError(f'manifest must contain exactly {allowed_tools(baselines)}, got {names}')
    sources = {tool['name']: tool.get('frozen_release') for tool in config['tools']}
    for tool in manifest['tools']:
        for asset in tool['assets']:
            if not asset['url'].startswith(base + '/'):
                raise ValueError(f"{tool['name']} {asset['name']} must download from this release")
        source = sources.get(tool['name'])
        if source:
            expected = copy.deepcopy(baseline_tool(baselines, source, tool['name']))
            for asset in expected['assets']:
                asset['url'] = f"{base}/{asset['url'].rsplit('/', 1)[1]}"
            if tool != expected:
                raise ValueError(f"{tool['name']} manifest entry differs from {source}")
        elif tool['name'] in TOOL_UPDATES:
            check_update(tool, baseline_tool(baselines, PRODUCTION_BASELINE, tool['name']), base)
        elif tool['name'] in NEW_CHANNELS:
            if tool['version'] != NEW_CHANNELS[tool['name']][1][len('cua-driver-rs-v'):]:
                raise ValueError(f"{tool['name']} manifest version differs from its pin")


def legacy_release():
    """Pin all outputs to driver-4-b except its legacy Mac package."""
    manifest = load_baseline(LEGACY_BASE)
    manifest['release_tag'] = LEGACY_TAG
    manifest['download_base'] = f'{CROSSBINS}/releases/download/{LEGACY_TAG}'
    lock = {'release_tag': LEGACY_TAG, 'tools': []}
    for tool in manifest['tools']:
        name = tool['name']
        entry = frozen_lock_entry({'name': name, 'frozen_release': LEGACY_BASE}, tool)
        if name == 'cua-driver':
            # Desktop keeps one version per tool. Windows and Linux reinstall the same bytes.
            tool['version'] = entry['version'] = '0.28.2-bearly.1'
            entry.pop('frozen_release')
            entry['tag'] = LEGACY_TAG
            for item in entry['assets']:
                item['normalized'] = f"{name}-{entry['version']}-{item['frozen_alias'][len(name) + 1:]}"
                if item['os'] == 'darwin':
                    item.update(upstream=SIGNED_FILE, download_url=SIGNED_SOURCE,
                                source_sha256=SIGNED_MAC, sha256=SIGNED_MAC)
        for asset, item in zip(tool['assets'], entry['assets']):
            asset['url'] = f"{manifest['download_base']}/{item['frozen_alias']}"
            asset['sha256'] = item['sha256']
        lock['tools'].append(entry)
    return lock, manifest


def stage_legacy(signed, output):
    if digest(signed) != SIGNED_MAC:
        raise ValueError('legacy Mac archive differs from the approved signing run')
    lock, _ = legacy_release()
    output.mkdir(parents=True, exist_ok=False)
    for tool in lock['tools']:
        for asset in tool['assets']:
            path = output / asset['normalized']
            if asset['download_url'] == SIGNED_SOURCE:
                shutil.copyfile(signed, path)
            else:
                fetch(asset['download_url'], path)
            if digest(path) != asset['sha256']:
                raise ValueError(f'{path.name} differs from its pin')
            shutil.copyfile(path, output / asset['frozen_alias'])
    return lock


def validate(config, lock=None, output=None, manifest=None, baselines=None):
    baselines = baselines_for(config) if baselines is None else baselines
    validate_config(config, baselines)
    if any(obj is not None and obj.get('release_tag') == LEGACY_TAG for obj in (lock, manifest)):
        expected, feed = legacy_release()
        if lock is not None and lock != expected:
            raise ValueError('legacy release lock differs from reviewed inputs')
        if manifest is not None and manifest != feed:
            raise ValueError('legacy release manifest differs from reviewed inputs')
        if output is not None:
            validate_outputs(output, {t['name']: t for t in expected['tools']})
        return
    frozen = frozen_entries(config, baselines)
    if lock is not None:
        validate_lock(config, lock, frozen, baselines)
    if output is not None:
        validate_outputs(output, frozen)
    if manifest is not None:
        validate_manifest(manifest, config, baselines)
        if output is not None and lock is not None:
            if manifest['release_tag'] != lock['release_tag']:
                raise ValueError('manifest and lock release tags differ')
            for tool in manifest['tools']:
                if tool['name'] not in TOOL_UPDATES:
                    continue
                for asset in tool['assets']:
                    alias = asset['url'].rsplit('/', 1)[1]
                    filename = f"{tool['name']}-{tool['version']}-{alias[len(tool['name'])+1:]}"
                    if digest(output / filename) != asset['sha256']:
                        raise ValueError(f"{tool['name']} manifest hash differs from signed output")


def fetch(url, destination):
    partial = destination.with_name(destination.name + '.part')
    for attempt in range(3):
        try:
            urllib.request.urlretrieve(url, partial)
            partial.replace(destination)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def stage(config, name, output):
    """Copy a frozen tool's files from its release, without touching upstream."""
    tool = next(tool for tool in config['tools'] if tool['name'] == name)
    release = tool.get('frozen_release')
    if not release:
        raise ValueError(f'{name} is not frozen')
    baselines = baselines_for(config)
    with urllib.request.urlopen(f'{CROSSBINS}/releases/download/{release}/manifest.json') as response:
        if hashlib.sha256(response.read()).hexdigest() != BASELINE_SHA256[release]:
            raise ValueError(f'{release} manifest.json no longer matches baseline/{release}.manifest.json')
    entry = frozen_lock_entry(tool, baseline_tool(baselines, release, name))
    output.mkdir(parents=True, exist_ok=True)
    for asset in entry['assets']:
        for filename in (asset['normalized'], asset['frozen_alias']):
            destination = output / filename
            if not destination.is_file() or digest(destination) != asset['sha256']:
                fetch(f'{CROSSBINS}/releases/download/{release}/{filename}', destination)
            if digest(destination) != asset['sha256']:
                raise ValueError(f'{filename} in {release} differs from its manifest hash')
    return entry


def frozen_filenames(config):
    return sorted(filename for entry in frozen_entries(config, baselines_for(config)).values()
                  for asset in entry['assets'] for filename in (asset['normalized'], asset['frozen_alias']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lock', action='store_true', help='check binaries.lock.json')
    parser.add_argument('--outputs', action='store_true', help='rehash every frozen file in output/')
    parser.add_argument('--manifest', action='store_true', help='check output/manifest.json')
    parser.add_argument('--stage', metavar='TOOL', help='copy a frozen tool from its release into output/')
    parser.add_argument('--frozen-files', action='store_true', help='list every frozen file name')
    parser.add_argument('--stage-legacy', type=Path, metavar='SIGNED_ARCHIVE')
    args = parser.parse_args()
    config = json.loads((ROOT / 'binaries.json').read_text())
    if args.stage_legacy:
        lock = stage_legacy(args.stage_legacy, ROOT / 'output')
        validate(config, lock=lock, output=ROOT / 'output')
        (ROOT / 'binaries.lock.json').write_text(json.dumps(lock, indent=2) + '\n')
    elif args.stage:
        print(json.dumps(stage(config, args.stage, ROOT / 'output')))
    elif args.frozen_files:
        print('\n'.join(frozen_filenames(config)))
    else:
        validate(config,
                 json.loads((ROOT / 'binaries.lock.json').read_text()) if args.lock else None,
                 ROOT / 'output' if args.outputs else None,
                 json.loads((ROOT / 'output' / 'manifest.json').read_text()) if args.manifest else None)
