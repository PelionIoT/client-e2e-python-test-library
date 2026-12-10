#!/usr/bin/env python3
"""Clouds and their credentials for a nucloud repo.

Stamped from IzumaNetworks/nucloud templates/nucloud-cloud.py; identical in every
repo. makehelp-nucloud.sh calls it. It reads .iz, then .izlocal, as structured
TOML: a stage is a top-level [machine.<key>] entry with at least one field of its
own; nested tables (.labels, .facts, .functions, .resources) are that machine's
metadata. izmm supplies encrypted credential facts through `izmm fact get --file`.
A local stage kubeconfig takes precedence for Kubernetes commands.

Commands (tab-separated output):
  stages                  <stage> <file> <remote> <note> per machine
  production              one production stage per line
  endpoints               <stage> <api url> per [nucloud] endpoints entry
  clouds                  every stage and endpoint, once each
  api <cloud>             the cloud's API URL
  value <cloud> <FIELD>   one credential value (FIELD as in FIELDS below)
  extra-fields            the fields EXTRA_ACCOUNTS passes per extra account
  kubeconfig <cloud> <path>  the stage kubeconfig, written mode 600
  check <cloud>...        prereqs lines for each cloud's credentials and API access
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zlib

try:
    import tomllib
except ImportError:  # Python < 3.11
    import tomli as tomllib

LAYERS = ('.iz', '.izlocal')
# Credential field -> fact name under cloud. (ACCOUNT=<name> selects cloud.accounts.<name>.).
FIELDS = {'API_KEY': 'api_key', 'API_URL': 'api_url', 'USER': 'admin_user',
          'PASSWORD': 'admin_password', 'ROOT_USER': 'root_user',
          'ROOT_PASSWORD': 'root_password', 'CONFIG_JSON': 'config_json',
          'ACCOUNT_ID': 'account_id'}
PUBLIC = {'API_URL'}  # every other field must be an encrypted fact
# EXTRA_ACCOUNTS=(<stage>=<name>) in nucloud.env: these fields of cloud.accounts.<name>. reach the suite
# as NUCLOUD_ACCOUNT_<NAME>_<FIELD>, beside the run's own account.
EXTRA_FIELDS = ('API_KEY', 'USER', 'PASSWORD', 'CONFIG_JSON')
# An account without its own root login (both facts) uses the stage's cloud.root_user and cloud.root_password.
ROOT_PAIR = ('ROOT_USER', 'ROOT_PASSWORD')
METADATA = {'labels', 'facts', 'functions', 'resources'}


class Problem(Exception):
    pass


def definition_view(root, view, bare=False):
    args = ['izmm', 'definition', 'show', '--view', view, '--format', 'json']
    if bare:
        args.append('--bare')
    run = subprocess.run(args, cwd=root, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
    if run.returncode:
        raise Problem('cannot resolve named .iz bases; check the izmm version, Git access and pinned revision')
    try:
        return json.loads(run.stdout)
    except ValueError as exc:
        raise Problem('izmm returned an invalid definition view') from exc


def layers(root='.', policy=False):
    """Read effective project machines or checked-in cloud policy."""
    project = Path(root) / '.iz'
    try:
        project_data = tomllib.loads(project.read_text()) if project.exists() else {}
    except tomllib.TOMLDecodeError as exc:
        raise Problem('.iz: ' + str(exc)) from exc
    if 'extends' in project_data:
        document = definition_view(root, 'document', bare=policy)
        if not isinstance(document, dict) or not isinstance(document.get('machine'), dict):
            raise Problem('izmm document view must include a machine table')
        if policy and 'clouds' in project_data['extends']:
            settings = document.get('nucloud', {})
            if not isinstance(settings, dict) or not all(key in settings for key in ('production', 'read_only', 'endpoints')):
                raise Problem('cannot verify the Nucloud policy from the pinned definition')
        if not policy:
            # The effective document includes unrelated machines from the operator's global file.
            provenance = definition_view(root, 'layers')
            selected = set()
            for row in provenance['machines']:
                layer = row['source']['layer']
                if layer in ('project', 'local') or layer.startswith('extends:'):
                    selected.add(row['machine'])
            document['machine'] = {k: v for k, v in document['machine'].items() if k in selected}
        return [('.iz', document)]
    out = []
    for name in LAYERS:
        path = Path(root) / name
        if path.is_file():
            try:
                out.append((name, tomllib.loads(path.read_text())))
            except tomllib.TOMLDecodeError as exc:
                raise Problem(name + ': ' + str(exc))
    return out


def notes(path):
    """{machine: the comment line directly above its [machine.<key>] header}."""
    found, last = {}, ''
    for line in Path(path).read_text().splitlines():
        s = line.strip()
        if s.startswith('#'):
            last = s.lstrip('#').strip()
            continue
        m = re.match(r'\[machine\.("?)([^".\]]+)\1\]$', s)
        if m:
            found[m.group(2)] = last
        if not s or s.startswith('['):
            last = ''
    return found


def machines(root='.'):
    """{stage: {'file', 'remote', 'note', 'fields', 'labels', 'facts'}} merged over the layers.

    A later layer replaces an earlier one field by field; a key whose merged
    table has no field of its own (only nested tables) is not a machine."""
    merged = {}
    for name, data in layers(root):
        table = data.get('machine', {})
        if not isinstance(table, dict):
            raise Problem(name + ': [machine] must be a table')
        comment = notes(Path(root) / name)
        for key, body in table.items():
            if not isinstance(body, dict):
                continue
            row = merged.setdefault(key, {'file': '', 'remote': '', 'note': '', 'fields': {}, 'labels': {}, 'facts': {}, 'fact_specs': {}})
            own = {k: v for k, v in body.items() if not isinstance(v, dict)}
            if own:
                row['file'] = name
                row['fields'].update(own)
                if comment.get(key):
                    row['note'] = comment[key]
            row['labels'].update(body.get('labels', {}))
            for fact, spec in body.get('facts', {}).items():
                if isinstance(spec, dict):
                    row['fact_specs'].setdefault(fact, {}).update(spec)
                    if 'value' in spec:
                        row['facts'][fact] = spec['value']
                else:
                    row['facts'][fact] = spec
    return {k: v for k, v in merged.items() if v['fields']}


def nucloud(root='.'):
    """The merged [nucloud] table: production list and endpoints, a later layer replacing a key."""
    out = {'production': [], 'endpoints': [], 'read_only': []}
    for _, data in layers(root, policy=True):
        table = data.get('nucloud', {})
        for key in out:
            if key in table:
                if not isinstance(table[key], list) or not all(isinstance(x, str) for x in table[key]):
                    raise Problem('[nucloud] ' + key + ' must be a list of strings')
                out[key] = table[key]
    return out


def endpoints(root='.'):
    out = {}
    for entry in nucloud(root)['endpoints']:
        name, sep, url = entry.partition('=')
        if not sep or not name or not url:
            raise Problem('[nucloud] endpoints entry must be <stage>=<api url>: ' + entry)
        out[name] = url
    return out


def clouds(root='.'):
    seen = list(machines(root))
    return seen + [s for s in endpoints(root) if s not in seen]


def fact_name(field):
    if field not in FIELDS:
        raise Problem('unknown credential field ' + field + ' (one of ' + ' '.join(FIELDS) + ')')
    account = os.environ.get('ACCOUNT')
    return 'cloud.' + ('accounts.' + account + '.' if account else '') + FIELDS[field]


_FACTS = {}


def facts(cloud):
    """{name: metadata row} for the cloud's facts (`izmm fact list`); no values."""
    if cloud not in _FACTS:
        r = subprocess.run(['izmm', 'fact', 'list', cloud, '--format', 'json'],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        if r.returncode:
            raise Problem('izmm fact list ' + cloud + ' failed')
        _FACTS[cloud] = {row['name']: row for row in json.loads(r.stdout or '{}').get('facts', [])}
    return _FACTS[cloud]


def read_fact(cloud, name, secret):
    """One fact's value through the supported private export; '' when the cloud has no such fact."""
    row = facts(cloud).get(name)
    if not row:
        return ''
    if secret and not row.get('secret'):
        raise Problem(cloud + '/' + name + ' must be an encrypted fact (izmm fact set --secret)')
    with tempfile.TemporaryDirectory(prefix='nucloud-fact-') as d:
        path = Path(d) / 'value'
        r = subprocess.run(['izmm', 'fact', 'get', cloud, name, '--file', str(path), '--format', 'json'],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        if r.returncode or not path.is_file():
            raise Problem('izmm fact get ' + cloud + ' ' + name + ' failed')
        return path.read_text().rstrip('\n')


def source(cloud, field):
    """The fact a credential field reads: the account's own, except a root field of an account that lacks
    either root fact, which reads the stage's cloud.root_* (one copy of the root login per stage)."""
    name = fact_name(field)
    if field == 'API_URL' and os.environ.get('ACCOUNT') and name not in facts(cloud):
        return 'cloud.api_url'
    if field in ROOT_PAIR and os.environ.get('ACCOUNT') and not all(fact_name(f) in facts(cloud) for f in ROOT_PAIR):
        return 'cloud.' + FIELDS[field]
    return name


def value(cloud, field):
    return read_fact(cloud, source(cloud, field), secret=field not in PUBLIC)


def api(cloud, root='.'):
    return value(cloud, 'API_URL') or endpoints(root).get(cloud) or 'https://api.' + cloud + '.izuma.io'


def izmm_guest(cloud, root='.'):
    """The guest `izmm info` resolves for the stage through .iz and .izlocal, or None."""
    info = ['izmm', 'info', cloud, '--format', 'json'] + (['-f', '.iz'] if (Path(root) / '.iz').is_file() else [])
    try:
        r = subprocess.run(info, capture_output=True, text=True, timeout=60, cwd=root, stdin=subprocess.DEVNULL)
    except OSError:
        raise Problem(f'izmm is not on PATH; stage {cloud} is resolved from .iz through it') from None
    return next((g for g in (json.loads(r.stdout).get('guests', []) if not r.returncode and r.stdout.strip() else [])
                 if g.get('definition') == cloud and g.get('remote')), None)


def lan_address(cloud, root='.'):
    """The machine's LAN address: the source of its default route (guest.ip is a CNI address on k3s).
    The guest and its remote come from `izmm info`, as stage_vm reads them."""
    hit = izmm_guest(cloud, root)
    if not hit:
        raise Problem(cloud + ' kubeconfig names the loopback address and ' + cloud + ' is no machine in .iz or .izlocal')
    guest, remote = hit.get('guest', cloud), hit['remote']
    r = subprocess.run(['izmm', 'direct', 'run', guest, '--provider', 'incus', '--remote', remote, '--format', 'json',
                        '--', 'ip', '-4', 'route', 'get', '1.1.1.1'], capture_output=True, text=True, timeout=180,
                       stdin=subprocess.DEVNULL)
    m = re.search(r'\bsrc (\d+\.\d+\.\d+\.\d+)', json.loads(r.stdout or '{}').get('stdout', '') if not r.returncode else '')
    if not m:
        raise Problem('cannot read ' + guest + "'s address on " + remote + '; is the VM running? (izmm list)')
    return m.group(1)


ROOM_FACTS = ('exonet.relay_url', 'exonet.room', 'exonet.receiver')


def transport(cloud, root='.'):
    """How images and Helm requests reach a stage: 'room' when it declares an Exonet room, else 'incus'.
    Production stages take no images, so they have no transport."""
    if cloud in nucloud(root)['production']:
        raise Problem(cloud + ' is a production stage; image targets refuse it')
    definitions = machines(root)
    if cloud not in definitions:
        raise Problem('no machine definition for ' + cloud)
    declared = definitions[cloud]['facts']
    missing = [name for name in ROOM_FACTS if not declared.get(name)]
    if len(missing) == len(ROOM_FACTS):
        return 'incus'
    if missing:
        raise Problem(cloud + ' declares part of an Exonet room; missing ' + ', '.join(missing))
    return 'room'


def room(cloud, root='.'):
    """(relay url, room id, receiver host:port) for a stage whose transport is 'room'."""
    if transport(cloud, root) != 'room':
        raise Problem(cloud + ' declares no Exonet room')
    declared = machines(root)[cloud]['facts']
    return tuple(str(declared[name]) for name in ROOM_FACTS)


def socks_port(cloud):
    """The loopback SOCKS5 port of this host's node in the stage's room: fixed per stage, so a
    kubeconfig issued elsewhere names the same port."""
    return 11000 + zlib.crc32(cloud.encode()) % 800


def membership(cloud, name):
    """This host's room membership file for a stage (exonet.yaml or upload-token), or None.
    `make stage-member` in Nucloud writes them; a file others can read is refused."""
    if Path(cloud).name != cloud or cloud in ('', '.', '..'):
        raise Problem('invalid stage name')
    base = Path(os.environ.get('NUCLOUD_STAGE_CONFIG', Path.home() / '.config' / 'nucloud' / 'stages'))
    path = base / cloud / name
    if not path.is_file():
        return None
    if path.stat().st_mode & 0o077:
        raise Problem(f'{path} must be readable by its owner only (chmod 600)')
    return path.read_text().strip()


def socks_open(port, host, dport, timeout=30):
    """A socket to host:dport through this host's SOCKS5 listener on 127.0.0.1:port; the room node
    resolves the name."""
    import socket
    try:
        s = socket.create_connection(('127.0.0.1', port), timeout=timeout)
    except OSError:
        raise Problem(f'no room node on 127.0.0.1:{port}; Nucloud setup joins the room') from None
    try:
        s.sendall(b'\x05\x01\x00')
        if s.recv(2) != b'\x05\x00':
            raise Problem('the room node refused the SOCKS5 greeting')
        name = host.encode()
        s.sendall(b'\x05\x01\x00\x03' + bytes([len(name)]) + name + int(dport).to_bytes(2, 'big'))
        reply = s.recv(4)
        if len(reply) < 2 or reply[1] != 0:
            raise Problem(f'{host}:{dport} is unreachable through the room')
        kind = reply[3] if len(reply) > 3 else 1
        length = 4 if kind == 1 else 16 if kind == 4 else s.recv(1)[0]
        s.recv(length + 2)  # the bound address and port
        s.settimeout(None)
        return s
    except BaseException:
        s.close()
        raise


def upload(cloud, src=None, root='.'):
    """Send a gzip `docker save` archive (stdin) to the stage's receiver through the room, with its
    SHA-256 and this host's upload token; return the receiver's reply."""
    import hashlib
    _, _, receiver = room(cloud, root)
    token = membership(cloud, 'upload-token')
    if not token:
        raise Problem(f'no membership for {cloud} on this host; on the management workstation run: '
                      f'make stage-member MACHINE={cloud} FOR=<this host>')
    host, _, dport = receiver.rpartition(':')
    src = src or sys.stdin.buffer
    with tempfile.TemporaryFile() as spool:
        digest, size = hashlib.sha256(), 0
        for chunk in iter(lambda: src.read(1 << 20), b''):
            digest.update(chunk)
            spool.write(chunk)
            size += len(chunk)
        if not size:
            raise Problem('empty image archive')
        spool.seek(0)
        sock = socks_open(socks_port(cloud), host, dport)
        try:
            with sock:
                sock.sendall(('PUT /images HTTP/1.1\r\nHost: %s\r\nContent-Type: application/gzip\r\n'
                              'Content-Length: %d\r\nX-Image-SHA256: %s\r\nConnection: close\r\n'
                              % (receiver, size, digest.hexdigest())).encode()
                             + b'Authorization: Bearer ' + token.encode() + b'\r\n\r\n')
                for chunk in iter(lambda: spool.read(1 << 20), b''):
                    sock.sendall(chunk)
                data = b''
                for part in iter(lambda: sock.recv(65536), b''):
                    data += part
        except OSError as e:
            raise Problem(f'the transfer to {receiver} was cut off ({e.strerror or e})') from None
    head, _, body = data.partition(b'\r\n\r\n')
    status = head.split(b' ', 2)
    code = int(status[1]) if len(status) > 1 and status[1].isdigit() else 0
    text = body.decode(errors='replace').strip()
    if code != 200:
        raise Problem(f'{cloud} receiver answered {code or "nothing"}: {text}')
    return text


def local_kubeconfig(cloud):
    """Return the operator's stage-specific Kubernetes configuration, when present."""
    if Path(cloud).name != cloud or cloud in ('', '.', '..'):
        raise Problem('invalid stage name')
    path = Path.home() / '.kube' / 'nucloud' / cloud
    if not path.is_file():
        return None
    r = subprocess.run(['kubectl', '--kubeconfig', str(path), 'config', 'current-context'],
                       capture_output=True, text=True, timeout=10)
    if r.returncode or r.stdout.strip() != cloud:
        raise Problem(f'{path}: current context must be {cloud}')
    return path


def kube_access(path):
    """Verify authenticated access to the Helm release store in the context namespace."""
    r = subprocess.run(['kubectl', '--kubeconfig', str(path), '--request-timeout=10s',
                        'auth', 'can-i', 'list', 'secrets'], capture_output=True, text=True, timeout=20)
    error = r.stderr.lower()
    if any(marker in error for marker in ('unauthorized', 'must be logged in', 'provide credentials')):
        raise Problem('Kubernetes API rejected the credential; renew the stage kubeconfig')
    if r.stdout.strip() == 'no':
        raise Problem('Kubernetes credential cannot list Helm release secrets in the context namespace')
    if r.returncode or r.stdout.strip() != 'yes':
        raise Problem('Kubernetes access check failed; verify the API connection and credential')


def write_kubeconfig(cloud, out, root='.'):
    """Write the local stage context or the resolved izmm kubeconfig with owner-only access."""
    if cloud not in machines(root) and not izmm_guest(cloud, root):
        raise Problem(f'stage {cloud} is not defined in .iz or .izlocal')
    local = local_kubeconfig(cloud)
    if local:
        # Flatten relative certificate paths before moving the config to a temporary directory.
        result = subprocess.run(['kubectl', '--kubeconfig', str(local), 'config', 'view',
                                 '--minify', '--flatten', '--raw'], capture_output=True, timeout=15)
        if result.returncode or not result.stdout.strip():
            raise Problem(f'cannot export Kubernetes context {cloud}')
        with os.fdopen(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(result.stdout)
        return
    if all(machines(root).get(cloud, {}).get('facts', {}).get(name) for name in ROOM_FACTS):
        raise Problem(f'missing ~/.kube/nucloud/{cloud}; {cloud} is reached through its Exonet room: on the '
                      f'management workstation run make stage-credential MACHINE={cloud} FOR=<this host>')
    text = read_fact(cloud, 'kubeconfig', secret=True)
    if not text:
        raise Problem(f'missing ~/.kube/nucloud/{cloud} and izmm fact {cloud}/kubeconfig; '
                      f'install a scoped kubeconfig at that path or store it with izmm fact set {cloud} kubeconfig --secret')
    if not text.startswith('apiVersion'):
        raise Problem(f'izmm fact {cloud}/kubeconfig does not contain a Kubernetes configuration')
    if re.search(r'server: https://(127\.0\.0\.1|localhost)[:/]', text):
        text = re.sub(r'server: https://(127\.0\.0\.1|localhost)', 'server: https://' + lan_address(cloud, root), text)
    else:
        # A stage VM's private address can change when it restarts; the stored kubeconfig keeps the one it had.
        stored = re.search(r'server: https://((?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.[\d.]+)(?=[:/])', text)
        if stored:
            try:
                current = lan_address(cloud, root)
            except Problem:
                current = stored.group(1)
            text = text.replace('server: https://' + stored.group(1), 'server: https://' + current)
    text = re.sub(r'(?m)^(\s*(?:- )?(?:name|cluster|user)|current-context): default$',
                  lambda m: m.group(1) + ': ' + cloud, text)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text if text.endswith('\n') else text + '\n')


def account_get(url, key):
    """HTTP status of the read-only GET /v3/accounts/me with the key, or an error word.

    curl reads the Authorization header from stdin, so the key is never in a process list."""
    if not url.startswith('https://'):
        return 'not https'
    r = subprocess.run(['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code}', '--proto', '=https', '--max-redirs', '0',
                        '--max-time', '15', '-H', '@-', url.rstrip('/') + '/v3/accounts/me'],
                       input='Authorization: Bearer ' + key + '\n', capture_output=True, text=True, timeout=30)
    code = r.stdout.strip()
    return int(code) if code.isdigit() and code != '000' else 'unreachable'


def color(name):
    return os.environ.get('NUCLOUD_CHECK_' + name, '')


def line(ok, name, text):
    word = 'ok  ' if ok else 'FAIL'
    print('  {}{}{}  {}{:<11}{} {}'.format(color('OK' if ok else 'FAIL'), word, color('OFF'),
                                            color('NAME'), name, color('OFF'), text), flush=True)
    return ok


def readable_secret(cloud, row):
    """True when izmm fact check could not open a stored secret but izmm fact get decrypts it to a
    nonempty value. On macOS, fact check reads the master key with keychain interaction disabled,
    which a keychain item whose access list names only the security tool refuses."""
    if row.get('status') != 'resolution_error' or not row.get('name', '').startswith('cloud.'):
        return False
    try:
        return bool(read_fact(cloud, row['name'], secret=True).strip())
    except Problem:
        return False


def declared_check(cloud, declared, wanted, account, root):
    sets = os.environ.get('NUCLOUD_FACT_SETS', '').split()
    groups = {workflow.strip() for spec in declared.values() if isinstance(spec, dict)
              for workflow in spec.get('required_for', '').split(',') if workflow.strip()}
    if os.environ.get('NUCLOUD_FACT_WORKFLOW') == 'deploy' and 'deploy' in groups:
        sets.append('deploy')
    for field in wanted:
        name = 'kubeconfig' if field == 'KUBECONFIG' else source(cloud, field)
        group = ('account-' if name.startswith('cloud.accounts.') else '') + name.split('.')[-1]
        if group in groups and group not in sets:
            sets.append(group)
    args = ['izmm', 'fact', 'check', cloud, '--format', 'json']
    for group in sets:
        args.extend(['--required-for', group])
    if account:
        args.extend(['--account', account])
    result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=120,
                            stdin=subprocess.DEVNULL)
    try:
        report = json.loads(result.stdout)
        unmet = [row for row in report['requirements'] if row['status'] != 'satisfied']
        failures = [row['name'] + ' ' + row['status'] for row in unmet if not readable_secret(cloud, row)]
        if report.get('error'):
            failures.append(report['error']['reason'])
        if failures or ((result.returncode or report['ok'] is not True) and not unmet):
            raise Problem(', '.join(failures) or 'izmm fact check failed')
    except (ValueError, KeyError, TypeError) as exc:
        raise Problem('install izmm with fact check support and retry make prereqs') from exc


def credential_days(path):
    """Days until the kubeconfig's bearer token expires, or None when it carries no expiry."""
    import base64
    m = re.search(r'(?m)^\s*token:\s*(\S+)', Path(path).read_text())
    if not m or m.group(1).count('.') != 2:
        return None
    part = m.group(1).split('.')[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
    except ValueError:
        return None
    return (claims['exp'] - time.time()) / 86400 if 'exp' in claims else None


def room_check(cloud, root='.'):
    """Four independent lines for a stage reached through its Exonet room: membership, receiver,
    Kubernetes authorization, credential lifetime. Returns the number of failed lines."""
    failed = 0
    issue = f'make stage-member MACHINE={cloud} FOR=<this host>'
    try:
        held = membership(cloud, 'upload-token') and membership(cloud, 'exonet.yaml')
        failed += not line(bool(held), cloud, 'room membership held' if held
                           else f'no room membership on this host; on the management workstation run: {issue}')
    except Problem as exc:
        failed += not line(False, cloud, 'room membership: ' + str(exc))
    try:
        receiver = room(cloud, root)[2]
        host, _, dport = receiver.rpartition(':')
        socks_open(socks_port(cloud), host, dport, timeout=10).close()
        line(True, cloud, f'receiver {receiver} reachable through the room')
    except (Problem, OSError) as exc:
        failed += not line(False, cloud, 'receiver: ' + str(exc))
    path = None
    try:
        path = local_kubeconfig(cloud)
        if not path:
            raise Problem(f'no ~/.kube/nucloud/{cloud}; on the management workstation run: '
                          f'make stage-credential MACHINE={cloud} FOR=<this host>')
        kube_access(path)
        line(True, cloud, 'Kubernetes authorized: can list Helm release secrets')
    except (Problem, OSError, subprocess.SubprocessError) as exc:
        failed += not line(False, cloud, 'Kubernetes: ' + str(exc))
    try:
        days = credential_days(path) if path else None
        if path is None:
            failed += not line(False, cloud, 'credential: none installed')
        elif days is None:
            line(True, cloud, 'credential carries no expiry')
        elif days <= 0:
            failed += not line(False, cloud, f'credential expired {int(-days)} day(s) ago; on the management workstation '
                                             f'run: make stage-credential MACHINE={cloud} FOR=<this host>')
        else:
            line(True, cloud, f'credential valid {int(days)} more day(s)')
    except (OSError, KeyError, TypeError) as exc:
        failed += not line(False, cloud, 'credential: ' + str(exc))
    return failed


def check(names, root='.'):
    """One credential line and one access line per cloud; exit status 1 on any failure."""
    wanted = os.environ.get('NUCLOUD_CREDENTIALS', 'API_KEY').split()
    given = os.environ.get('ACCOUNT')
    per_stage = dict(p.split('=', 1) for p in os.environ.get('NUCLOUD_ACCOUNTS', '').split() if '=' in p)
    failed = 0
    definitions = machines(root)
    for cloud in names:
        account = given or per_stage.get(cloud)  # each stage's own account (ACCOUNTS in nucloud.env)
        if account:
            os.environ['ACCOUNT'] = account
        else:
            os.environ.pop('ACCOUNT', None)
        try:
            if cloud in definitions:
                declared_check(cloud, definitions[cloud]['fact_specs'], wanted, account, root)
            elif cloud not in endpoints(root) or os.environ.get('NUCLOUD_FACT_SETS', '').strip():
                raise Problem('required facts need a machine definition for ' + cloud)
            if os.environ.get('NUCLOUD_FACT_WORKFLOW') == 'deploy' and not wanted:
                if os.environ.get('NUCLOUD_SELECTED_STAGE') == cloud and cloud in definitions \
                        and all(definitions[cloud]['facts'].get(name) for name in ROOM_FACTS):
                    failed += room_check(cloud, root)
                    continue
                if cloud not in definitions:
                    if os.environ.get('NUCLOUD_SELECTED_STAGE') == cloud:
                        raise Problem('API-only stage has no Kubernetes deployment target')
                    print(f'  note  {cloud:<11} API-only stage; no Kubernetes deployment target')
                    continue
                path = local_kubeconfig(cloud)
                if path:
                    kube_access(path)
                    credential = str(path)
                else:
                    with tempfile.TemporaryDirectory(prefix='nucloud-kc-') as d:
                        kc = Path(d) / 'kubeconfig'
                        write_kubeconfig(cloud, kc, root)
                        kube_access(kc)
                    credential = 'izmm'
                line(True, cloud, f'Kubernetes access verified via {credential} (can list Helm release secrets)')
                continue
            rows = facts(cloud) if wanted else {}
            missing, plain = [], []
            for field in wanted:
                name = 'kubeconfig' if field == 'KUBECONFIG' else source(cloud, field)
                row = rows.get(name)
                if not row:
                    missing.append(name)
                elif field not in PUBLIC and not row.get('secret'):
                    plain.append(name)
            if missing or plain:
                failed += not line(False, cloud, '; '.join(
                    ([('missing ' + ', '.join(missing))] if missing else []) +
                    ([('not encrypted ' + ', '.join(plain))] if plain else [])))
                continue
            denied = []
            if 'API_KEY' in wanted:
                status = account_get(api(cloud, root), value(cloud, 'API_KEY'))
                if status != 200:
                    denied.append('GET /v3/accounts/me ' + str(status))
            if 'KUBECONFIG' in wanted:
                with tempfile.TemporaryDirectory(prefix='nucloud-kc-') as d:
                    kc = Path(d) / 'kubeconfig'
                    write_kubeconfig(cloud, kc)
                    r = subprocess.run(['kubectl', '--kubeconfig', str(kc), '--request-timeout=10s', 'get', '--raw=/readyz'],
                                       capture_output=True, text=True, timeout=20)
                    if r.returncode or r.stdout.strip() != 'ok':
                        denied.append('kubernetes /readyz')
            what = ', '.join(f.lower() for f in wanted) or 'required facts checked'
            if denied:
                failed += not line(False, cloud, what + ' present; denied: ' + ', '.join(denied))
            else:
                failed += not line(True, cloud, what + (' (encrypted facts), read access verified' if wanted else ''))
        except (Problem, OSError, subprocess.SubprocessError, ValueError) as exc:
            failed += not line(False, cloud, str(exc))
    return 1 if failed else 0


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ('', [])
    if cmd == 'stages':
        for name, row in machines().items():
            print('\t'.join((name, row['file'], str(row['fields'].get('remote', '')), row['note'])))
    elif cmd == 'production':
        print('\n'.join(nucloud()['production']))
    elif cmd == 'read-only':
        print('\n'.join(nucloud()['read_only']))
    elif cmd == 'endpoints':
        for name, url in endpoints().items():
            print(name + '\t' + url)
    elif cmd == 'clouds':
        print('\n'.join(clouds()))
    elif cmd == 'api' and len(args) == 1:
        print(api(args[0]))
    elif cmd == 'value' and len(args) == 2:
        print(value(*args), end='')
    elif cmd == 'extra-fields':
        print(' '.join(EXTRA_FIELDS))
    elif cmd == 'env' and len(args) == 1:
        # KEY=VALUE for each credential field the cloud (or ACCOUNT=<name>) holds, for scripts
        # that parse env-style input; read on stdin or a pipe, never written to a file
        for field in FIELDS:
            v = value(args[0], field)
            if v:
                print(field + '=' + v)
    elif cmd == 'kubeconfig' and len(args) == 2:
        write_kubeconfig(*args)
    elif cmd == 'check' and args:
        return check(args)
    elif cmd == 'transport' and len(args) == 1:
        print(transport(args[0]))
    elif cmd == 'room' and len(args) == 1:
        print('\t'.join(room(args[0])))
    elif cmd == 'socks-port' and len(args) == 1:
        print(socks_port(args[0]))
    elif cmd == 'upload' and len(args) == 1:
        print(upload(args[0]))
    else:
        raise Problem('usage: nucloud-cloud.py stages|production|read-only|endpoints|clouds|api <cloud>|value <cloud> <FIELD>|extra-fields|env <cloud>|kubeconfig <cloud> <path>|check <cloud>...|transport <cloud>|room <cloud>|socks-port <cloud>|upload <cloud> < archive.tar.gz')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (Problem, subprocess.TimeoutExpired) as exc:
        print('error: ' + str(exc), file=sys.stderr)
        sys.exit(1)
