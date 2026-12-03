"""Google Cloud metadata inventory and generation-checked cleanup operations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

import httpx

from publication.gcs import GCloudStore, command, generation
from publication.releases import _json
from publication.selection import read_selection
from retention.plans import validate_plan


SERVICES = ('nfldb', 'nfldb-native-preview')


def scope(project, bucket, region='us-central1'):
    if (not re.fullmatch(r'[a-z][a-z0-9-]+', project)
            or not re.fullmatch(r'[a-z0-9][a-z0-9._-]+[a-z0-9]', bucket)
            or not re.fullmatch(r'[a-z]+-[a-z0-9]+[0-9]', region)):
        raise ValueError('Use explicit project, bucket and region identifiers')
    return dict(project=project, bucket=bucket, region=region, root=f'gs://{bucket}/native',
                repository=f'{region}-docker.pkg.dev/{project}/nfldb')


class Cloud:
    def __init__(self, selected_scope, *, store=None):
        if selected_scope != scope(selected_scope['project'], selected_scope['bucket'], selected_scope['region']):
            raise ValueError('Unsupported cleanup scope')
        self.scope = selected_scope
        self.store = store or GCloudStore()
        self.command = command()
        self._image_labels = {}

    def run(self, *args):
        return subprocess.run([*self.command, '--quiet', '--project='+self.scope['project'], *args],
                              stdout=subprocess.PIPE, check=True, timeout=1800).stdout

    def json(self, *args):
        output = args if any(arg.startswith('--format=') for arg in args) else (*args, '--format=json')
        return json.loads(self.run(*output))

    def services(self):
        # Do not request service specs: they can include application credentials.
        services = self.json('run', 'services', 'list',
                             '--format=json(metadata.name,metadata.labels,status.traffic,status.latestReadyRevisionName)')
        if any(service['metadata']['name'] not in SERVICES
               or service['metadata'].get('labels', {}).get('cloud.googleapis.com/location') != self.scope['region']
               for service in services):
            raise ValueError('Review unrecognized Cloud Run services or regions before cleaning this repository')
        return sorted(services, key=lambda s: s['metadata']['name'])

    def images(self):
        result = []
        for item in self.json('artifacts', 'docker', 'images', 'list', self.scope['repository'], '--include-tags'):
            uri = item['package']+'@'+item['version']
            if (not re.fullmatch(re.escape(self.scope['repository'])+r'/[a-z0-9][a-z0-9_.-]*', item['package'])
                    or not re.fullmatch(r'sha256:[0-9a-f]{64}', item['version'])):
                raise ValueError('Image escaped cleanup scope')
            if item['metadata'].get('mediaType') not in (
                    'application/vnd.docker.distribution.manifest.v2+json',
                    'application/vnd.oci.image.manifest.v1+json'):
                raise ValueError('Review multi-platform image dependencies before cleanup')
            result.append(dict(uri=uri, package=item['package'], tags=sorted(item.get('tags', [])),
                               bytes=int(item['metadata'].get('imageSizeBytes', 0)), created_at=item['createTime'],
                               release_sha256=None))
        missing = [image for image in result if image['package'].endswith('/nfldb-native')
                   and image['uri'] not in self._image_labels]
        if missing:
            # Keep credentials in memory and send them only to the validated
            # Google registry host. Config blobs are metadata, never image layers.
            token = self.run('auth', 'print-access-token').decode().strip()
            with httpx.Client(timeout=30, follow_redirects=False,
                              headers={'Authorization':'Bearer '+token}) as client:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    digests = list(pool.map(lambda image: image_release(client, image['uri']), missing))
            self._image_labels.update({image['uri']: digest for image, digest in zip(missing, digests)})
        for image in result:
            image['release_sha256'] = self._image_labels.get(image['uri'])
        return sorted(result, key=lambda image: image['uri'])

    def objects(self):
        entries = json.loads(self.run('storage', 'ls', '--recursive', '--json', self.scope['root']+'/**'))
        result = []
        for item in entries:
            if item['type'] != 'cloud_object':
                continue
            meta = item['metadata']
            if meta['bucket'] != self.scope['bucket'] or not meta['name'].startswith('native/'):
                raise ValueError('Object escaped cleanup scope')
            result.append(dict(uri=f"gs://{meta['bucket']}/{meta['name']}",
                               generation=generation(str(meta['generation'])), bytes=int(meta['size']),
                               md5=meta.get('md5Hash'), created_at=meta['timeCreated'],
                               storage_class=meta['storageClass']))
        return sorted(result, key=lambda obj: obj['uri'])

    def inventory(self, *, evidence=()):
        objects, services = self.objects(), self.services()
        images = self.images()
        local = {}
        for path in evidence:
            value = json.loads(Path(path).read_bytes())
            name = next((n for n in SERVICES if value['revision'].startswith(n+'-n-')), None)
            if not name or name in local or value.get('status') != 'verified':
                raise ValueError('Use one verified deployment result per service')
            local[name] = value

        pointers, guards = [], []
        publications, groups = {}, {}
        for obj in objects:
            relative = obj['uri'][len(self.scope['root'])+1:]
            if relative.startswith('releases/'):
                parts = relative.split('/')
                if len(parts) != 3 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', parts[1]):
                    raise ValueError('Unexpected nested release path; manual review required')
                groups.setdefault(obj['uri'].rsplit('/', 1)[0], []).append(obj)
                if parts[2] == 'publication.json':
                    publications[obj['uri']] = obj
            elif relative.endswith('.json'):
                if obj['bytes'] > 1024*1024:
                    raise ValueError('Oversized retention/selection metadata')
                raw = self.store.read(obj['uri'], obj['generation'])
                value = json.loads(raw)
                if value.get('kind') == 'native_nfl_selection':
                    selected = read_selection(obj['uri'], self.store)
                    if selected['pointer_generation'] != obj['generation']:
                        raise ValueError('Selection changed during inventory')
                    pointers.append(dict(uri=obj['uri'], generation=obj['generation'], **selected['selection']))
                    guards.append(obj)
                if relative.startswith('retention/'):
                    guards.append(obj)
                    name = relative.removeprefix('retention/').removesuffix('.json')
                    if name in local:
                        raise ValueError('Do not replace a persisted deployment record with local evidence')
                    if name in SERVICES and value.get('kind') == 'native_retention_deployment':
                        local[name] = value

        def marker(entry):
            uri, obj = entry
            if obj['bytes'] > 1024*1024:
                raise ValueError('Oversized publication metadata')
            return uri, json.loads(self.store.read(uri, obj['generation']))

        with ThreadPoolExecutor(max_workers=4) as pool:
            markers = dict(pool.map(marker, publications.items()))
        if not any(p['uri'] == self.scope['root']+'/production/current.json' for p in pointers):
            raise ValueError('Production selection is missing; refuse cleanup')
        releases = []
        for destination, members in sorted(groups.items()):
            releases.append(dict(destination=destination, objects=members,
                                 created_at=max(obj['created_at'] for obj in members),
                                 publication=markers.get(destination+'/publication.json', {})))
        for pointer in pointers:
            if pointer['destination'] in groups:
                obj = publications.get(pointer['destination']+'/publication.json')
                if (not obj or obj['generation'] != pointer['manifest_generation']
                        or fingerprint_bytes(self.store.read(obj['uri'], obj['generation'])) != pointer['manifest_sha256']):
                    raise ValueError('Selected publication identity differs from its pointer')

        running = []
        for service in services:
            name = service['metadata']['name']
            versions = self.json('run', 'revisions', 'list', '--service='+name,
                                 '--region='+self.scope['region'],
                                 '--format=json(metadata.name,status.imageDigest)')
            refs = {r['metadata']['name']: r['status'].get('imageDigest') for r in versions}
            running.append(dict(name=name, traffic=sorted({t['revisionName'] for t in service['status']['traffic']}),
                                serving=sorted({t['revisionName'] for t in service['status']['traffic'] if t.get('percent', 0)>0}),
                                revisions=refs, deployment=local.get(name)))
        if not any(s['name'] == 'nfldb' for s in running):
            raise ValueError('Production service is missing; refuse cleanup')
        return dict(scope=self.scope, images=images, releases=releases,
                    pointers=sorted(pointers, key=lambda p: p['uri']), services=running,
                    guards=sorted(guards, key=lambda obj: obj['uri']), cloud_services=services)

    def check_references(self, inventory):
        if self.services() != inventory['cloud_services']:
            raise ValueError('Cloud Run references changed; stop cleanup')
        for obj in inventory['guards']:
            if str(self.store.stat(obj['uri'])['generation']) != obj['generation']:
                raise ValueError('Release selection or deployment record changed; stop cleanup')

    def check_permissions(self, plan):
        token = self.run('auth', 'print-access-token').decode().strip()
        with httpx.Client(timeout=30, follow_redirects=False, headers={'Authorization':'Bearer '+token}) as client:
            if plan['delete']['images']:
                required = {'artifactregistry.tags.delete', 'artifactregistry.versions.delete'}
                resource = f"projects/{self.scope['project']}/locations/{self.scope['region']}/repositories/nfldb"
                response = client.post('https://artifactregistry.googleapis.com/v1/'+resource+':testIamPermissions',
                                       json={'permissions':sorted(required)})
                response.raise_for_status()
                if not required <= set(response.json().get('permissions', [])):
                    raise PermissionError('Image deletion permissions are missing; no cleanup performed')
            if plan['delete']['releases']:
                response = client.get(f"https://storage.googleapis.com/storage/v1/b/{self.scope['bucket']}/iam/testPermissions",
                                      params={'permissions':'storage.objects.delete'})
                response.raise_for_status()
                if 'storage.objects.delete' not in response.json().get('permissions', []):
                    raise PermissionError('Bucket deletion permission is missing; no cleanup performed')

    def apply(self, plan):
        inventory = self.inventory()
        validate_plan(plan, inventory)
        self.check_permissions(plan)
        deleted = []
        # Remove the completion marker first, so an incomplete deletion cannot
        # subsequently be selected as a complete bundle. Never recurse or use wildcards.
        for bundle in plan['delete']['releases']:
            self.check_references(inventory)
            for obj in sorted(bundle['objects'], key=lambda o: (not o['uri'].endswith('/publication.json'), o['uri'])):
                self.run('storage', 'rm', obj['uri'], '--if-generation-match='+obj['generation'])
                deleted.append(obj['uri'])
        for image in plan['delete']['images']:
            self.check_references(inventory)
            fresh = {i['uri']: i for i in self.images()}
            if fresh.get(image['uri']) != image:
                raise ValueError('Image tags or identity changed; stop cleanup')
            self.run('artifacts', 'docker', 'images', 'delete', image['uri'], '--delete-tags')
            deleted.append(image['uri'])
        return dict(status='completed', deleted=deleted)

    def record_deployment(self, evidence):
        result = json.loads(Path(evidence).read_bytes())
        name = next((n for n in SERVICES if result['revision'].startswith(n+'-n-')), None)
        if not name or result.get('status') != 'verified':
            raise ValueError('Use a verified native deployment result')
        service = next((s for s in self.services() if s['metadata']['name'] == name), None)
        if (not service or not any(t.get('percent') == 100 and t['revisionName'] == result['revision']
                                  for t in service['status']['traffic'])):
            raise ValueError('Deployment result no longer matches live traffic')
        revision = self.json('run', 'revisions', 'describe', result['revision'],
                             '--region='+self.scope['region'], '--format=json(status.imageDigest)')
        if revision['status']['imageDigest'] != result['image']:
            raise ValueError('Deployment image differs from verified evidence')
        uri = self.scope['root']+'/retention/'+name+'.json'
        matches = [obj for obj in self.objects() if obj['uri'] == uri]
        expected = matches[0]['generation'] if matches else '0'
        if result['previous_revision'] == result['revision']:
            previous = json.loads(self.store.read(uri, expected)) if matches else {}
            if (previous.get('kind') != 'native_retention_deployment'
                    or previous.get('format_version') != 1 or previous.get('status') != 'verified'
                    or previous.get('revision') != result['revision'] or previous.get('image') != result['image']
                    or not isinstance(previous.get('previous_revision'), str)
                    or previous['previous_revision'] == result['revision']):
                raise ValueError('A no-op rollback cannot establish missing rollback evidence; repair the record')
            return dict(uri=uri, status='unchanged', revision=result['revision'])
        record = dict(result, kind='native_retention_deployment', format_version=1,
                      recorded_at=datetime.now(timezone.utc).isoformat())
        with tempfile.TemporaryDirectory(prefix='nfl-retention-record-') as temporary:
            path = Path(temporary)/'deployment.json'
            digest = _json(path, record)
            self.store.replace(uri, path, digest['md5'], expected)
        return dict(uri=uri, status='recorded', revision=result['revision'])


def fingerprint_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _registry_json(client, url, digest):
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError('Invalid registry metadata digest')
    data = bytearray()
    with client.stream('GET', url, headers={'Accept':
            'application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json'}) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 1024*1024:
                raise ValueError('Oversized image metadata')
    if 'sha256:'+hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Image metadata differs from its immutable digest')
    return json.loads(data)


def image_release(client, uri):
    package, digest = uri.rsplit('@', 1)
    host, path = package.split('/', 1)
    base = 'https://'+host+'/v2/'+path
    manifest = _registry_json(client, base+'/manifests/'+digest, digest)
    config_digest = manifest['config']['digest']
    config = _registry_json(client, base+'/blobs/'+config_digest, config_digest)
    release = (config.get('config', {}).get('Labels') or {}).get('nfldb.release.sha256')
    if release is not None and not re.fullmatch('[0-9a-f]{64}', release):
        raise ValueError('Invalid image release label')
    return release
