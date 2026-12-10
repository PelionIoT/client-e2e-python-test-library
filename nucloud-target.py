#!/usr/bin/env python3
"""Verify a suite's HTTPS origin and write policy against its selected cloud."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

CONTAINER_RECORD = Path('/run/nucloud-target.json')


def https_origin(url):
    """Return the HTTPS origin, preserving explicit nondefault ports."""
    invalid = ValueError('the cloud API requires an HTTPS origin')
    if not isinstance(url, str) or not re.fullmatch(r'[!-~]+', url):
        raise invalid
    if any(c in url for c in '%\\@?#'):
        raise invalid
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise invalid from None
    if parsed.scheme != 'https' or not host or parsed.path not in ('', '/') or parsed.netloc.endswith(':') or port == 0:
        raise invalid
    if ':' in host:
        try:
            host = '[' + ipaddress.IPv6Address(host).compressed + ']'
        except ValueError:
            raise invalid from None
    elif len(host) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                                    for label in host.split('.')):
        raise invalid
    # Check the complete authority, including what the parser treats as a bracket or port suffix.
    match = re.fullmatch(r'(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]+)?', parsed.netloc)
    if not match:
        raise invalid
    return 'https://' + host + (':' + str(port) if port not in (None, 443) else '')


def selected(machine):
    """Read only the selected cloud's public endpoint and policy from the host registry."""
    cloud = runpy.run_path(str(Path(__file__).resolve().with_name('nucloud-cloud.py')))
    try:
        if not machine or machine not in cloud['clouds']():
            raise ValueError('select a cloud registered in .iz or .izlocal')
        account = os.getenv('ACCOUNT') or ''
        config_url = cloud['endpoints']().get(machine)
        read = cloud['read_fact']
        stage_url = read(machine, 'cloud.api_url', False)
        origin = https_origin(stage_url or config_url or ('https://api.' + machine + '.izuma.io'))
        if account:
            actor_url = read(machine, 'cloud.accounts.' + account + '.api_url', False)
            if actor_url:
                actor_origin = https_origin(actor_url)
                if actor_origin != origin and (not config_url or actor_origin != https_origin(config_url)):
                    raise ValueError('the selected account API does not belong to the registered cloud')
                origin = actor_origin
        record = {'version': 1, 'stage': machine, 'account': account, 'origin': origin,
                  'read_only': machine in cloud['nucloud']()['read_only']}
        machine_facts = cloud['machines']().get(machine, {}).get('facts', {})
        for role in ('bootstrap', 'lwm2m', 'lwm2m_tcp'):
            fact = role + '_origin'
            if fact in machine_facts:
                uri = machine_facts[fact]
                if not isinstance(uri, str) or not uri.startswith('coaps://'):
                    raise ValueError('the configured device listener requires a coaps origin')
                https_origin('https://' + uri[len('coaps://'):])
                record[fact] = uri
        catalog = Path(__file__).resolve().with_name('nucloud-device-origins.json')
        if catalog.is_file():
            data = json.loads(catalog.read_text())
            if data.get('version') != 1:
                raise ValueError('unsupported public device catalog')
            entry = data['stages'].get(origin)
            if entry:
                check = runpy.run_path(str(catalog.with_name('nucloud-device-target.py')))['registered_origin']
                for role in ('bootstrap', 'lwm2m', 'lwm2m_tcp'):
                    if role + '_origin' in record:
                        continue
                    listeners = entry['listeners'].get(role)
                    if not isinstance(listeners, list) or not listeners:
                        raise ValueError('invalid public device listener list')
                    record[role + '_origins'] = [check(listener) for listener in listeners]
        return record
    except cloud['Problem']:
        raise ValueError('cannot read the selected cloud registry or its public endpoint facts') from None


def check_domain(url, prohibited):
    host = urlsplit(url).hostname
    if prohibited and (host == prohibited or host.endswith('.' + prohibited)):
        raise ValueError('the suite refuses the configured production domain')


def verify(record, write=False, prohibited=None):
    if not isinstance(record, dict) or record.get('version') != 1 or not isinstance(record.get('read_only'), bool):
        raise ValueError('invalid cloud target binding')
    if not os.environ.get('NUCLOUD_STAGE') or record['stage'] != os.environ['NUCLOUD_STAGE']:
        raise ValueError('the requested stage differs from the selected machine')
    if record['account'] != (os.getenv('ACCOUNT') or ''):
        raise ValueError('the requested account differs from the selected account')
    if record['origin'] != https_origin(os.getenv('NUCLOUD_API_URL')):
        raise ValueError('the API origin differs from the registered cloud')
    check_domain(record['origin'], prohibited)
    if write and record['read_only']:
        raise ValueError('the selected cloud permits only read-only tests')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command')
    sub.add_parser('api').add_argument('machine')
    install = sub.add_parser('install')
    install.add_argument('machine')
    install.add_argument('container')
    for name in ('verify', 'verify-host'):
        verify_cli = sub.add_parser(name)
        verify_cli.add_argument('--write', action='store_true')
        verify_cli.add_argument('--deny-domain', metavar='DOMAIN')
    args = parser.parse_args()
    if not args.command:
        parser.error('a target command is required')
    if args.command == 'verify':
        try:
            text = CONTAINER_RECORD.read_text()
        except FileNotFoundError:
            raise ValueError('missing cloud target binding; use the registered machine runner') from None
        verify(json.loads(text), args.write, args.deny_domain)
    elif args.command == 'verify-host':
        verify(selected(os.getenv('MACHINE')), args.write, args.deny_domain)
    else:
        record = selected(args.machine)
        if args.command == 'api':
            print(record['origin'])
            return
        verify(record)
        # Copy before start. The Docker client can reach a remote daemon without a host bind mount.
        with tempfile.TemporaryDirectory(prefix='nucloud-target-') as directory:
            path = Path(directory) / CONTAINER_RECORD.name
            path.write_text(json.dumps(record) + '\n')
            path.chmod(0o444)
            subprocess.run(['docker', 'cp', str(path), args.container + ':' + str(CONTAINER_RECORD)], check=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print('cloud target: ' + str(exc), file=sys.stderr)
        sys.exit(2)
