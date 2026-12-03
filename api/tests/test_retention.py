"""Retained production/rollback references must survive every cleanup path."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

import httpx
import pytest

from publication.releases import PAYLOADS
from retention.cloud import Cloud, image_release, scope
from retention.plans import build_plan, validate_plan


NOW = datetime.now(timezone.utc)
SCOPE = scope('test-project', 'test-bucket')


@pytest.fixture
def inventory():
    images, releases = [], []
    for number in range(1, 7):
        created = (NOW-timedelta(days=20-number)).isoformat()
        digest = hashlib.sha256(f'release-{number}'.encode()).hexdigest()
        image = SCOPE['repository']+'/nfldb-native@sha256:'+str(number)*64
        images.append(dict(uri=image, package=SCOPE['repository']+'/nfldb-native', created_at=created,
                           bytes=100, tags=['a'*40+'-'+digest[:16]+f'-{number}-1'], release_sha256=digest))
        destination = SCOPE['root']+f'/releases/refresh-{number}-1'
        names = {'reservation.json', 'publication.json', *PAYLOADS}
        objects = [dict(uri=destination+'/'+name, generation=str(number), bytes=10,
                        md5='checksum', created_at=created) for name in sorted(names)]
        publication = dict(kind='native_nfl_publication', format_version=1, destination=destination,
                           files={name:dict(generation=str(number), bytes=10, md5='checksum',
                                            sha256=digest if name=='release.json' else 'a'*64) for name in PAYLOADS})
        releases.append(dict(destination=destination, objects=objects, created_at=created, publication=publication))
    service = dict(name='nfldb', traffic=['live'], serving=['live'],
                   revisions={'live':images[0]['uri'], 'rollback':images[1]['uri']},
                   deployment=dict(status='verified', revision='live', previous_revision='rollback', image=images[0]['uri']))
    return dict(scope=SCOPE, images=images, releases=releases, services=[service],
                pointers=[dict(destination=releases[0]['destination'])], guards=[], cloud_services=[])


def test_old_live_and_rollback_survive_with_recent_history_and_all_inputs(inventory):
    plan = build_plan(inventory, now=NOW)
    assert plan['blockers'] == []
    assert [i['uri'] for i in plan['delete']['images']] == [inventory['images'][2]['uri']]
    assert [r['destination'] for r in plan['delete']['releases']] == [inventory['releases'][2]['destination']]
    assert plan['summary']['delete_objects'] == len({'reservation.json', 'publication.json', *PAYLOADS})
    assert all('/refresh-3-1/' in o['uri'] for r in plan['delete']['releases'] for o in r['objects'])
    assert validate_plan(plan, inventory, now=NOW) == plan


def test_split_or_tagged_preview_traffic_is_protected(inventory):
    service = inventory['services'][0]
    service['traffic'].append('preview-tag')
    service['revisions']['preview-tag'] = inventory['images'][2]['uri']
    plan = build_plan(inventory, now=NOW)
    assert not plan['delete']['images'] and not plan['delete']['releases']


def test_untagged_rollback_still_protects_its_database(inventory):
    inventory['images'][1]['tags'] = []
    kept = build_plan(inventory, now=NOW)['keep']['releases']
    assert any(r['destination']==inventory['releases'][1]['destination'] for r in kept)


def test_missing_release_identity_on_retained_native_image_blocks_cleanup(inventory):
    inventory['images'][1]['release_sha256'] = None
    assert build_plan(inventory, now=NOW)['blockers']


@pytest.mark.parametrize('change', ['missing', 'stale', 'wrong-image', 'missing-rollback', 'same-rollback'])
def test_missing_or_stale_deployment_proof_blocks_all_application(inventory, change):
    service = inventory['services'][0]
    if change == 'missing':
        service['deployment'] = None
    elif change == 'stale':
        service['deployment']['revision'] = 'not-serving'
    elif change == 'wrong-image':
        service['deployment']['image'] = 'other-image'
    elif change == 'same-rollback':
        service['deployment']['previous_revision'] = service['deployment']['revision']
    else:
        service['deployment']['previous_revision'] = 'missing-revision'
    plan = build_plan(inventory, now=NOW)
    assert plan['blockers']
    with pytest.raises(ValueError, match='blockers'):
        validate_plan(plan, inventory, now=NOW)


@pytest.mark.parametrize('damage', ['extra-object', 'missing-object', 'replaced-generation', 'unknown-publication'])
def test_incomplete_or_modified_bundles_are_kept(inventory, damage):
    bundle = inventory['releases'][2]
    if damage == 'extra-object':
        bundle['objects'].append(dict(bundle['objects'][0], uri=bundle['destination']+'/unknown.bin'))
    elif damage == 'missing-object':
        bundle['objects'].pop()
    elif damage == 'replaced-generation':
        bundle['publication']['files']['nfl.duckdb']['generation'] = '999'
    else:
        bundle['publication']['kind'] = 'unknown'
    assert build_plan(inventory, now=NOW)['delete']['releases'] == []


def test_new_object_or_explicit_keep_tag_protects_old_content(inventory):
    inventory['releases'][2]['objects'][0]['created_at'] = NOW.isoformat()
    inventory['images'][2]['tags'].append('keep-investigation')
    plan = build_plan(inventory, now=NOW)
    assert not plan['delete']['releases'] and not plan['delete']['images']


def test_nonstandard_storage_requires_manual_review(inventory):
    inventory['releases'][2]['objects'][0]['storage_class'] = 'COLDLINE'
    assert not build_plan(inventory, now=NOW)['delete']['releases']


def test_selected_but_not_deployed_release_is_protected(inventory):
    inventory['pointers'].append(dict(destination=inventory['releases'][2]['destination']))
    assert not build_plan(inventory, now=NOW)['delete']['releases']


def test_new_pointer_changed_tags_and_modified_plan_cannot_be_applied(inventory):
    plan = build_plan(inventory, now=NOW)
    for change in ('pointer', 'tag', 'plan'):
        current, altered = deepcopy(inventory), deepcopy(plan)
        if change == 'pointer':
            current['pointers'].append(dict(destination=current['releases'][2]['destination']))
        elif change == 'tag':
            current['images'][2]['tags'].append('keep-new-reference')
        else:
            altered['delete']['releases'][0]['objects'][0]['uri'] = 'gs://other-bucket/sentinel'
        with pytest.raises(ValueError, match='changed'):
            validate_plan(altered, current, now=NOW)


def test_expired_plan_is_rejected(inventory):
    plan = build_plan(inventory, now=NOW)
    with pytest.raises(ValueError, match='fresh'):
        validate_plan(plan, inventory, now=NOW+timedelta(hours=7))


class FakeCloud(Cloud):
    def __init__(self, inventory):
        self.value = deepcopy(inventory)
        self.commands = []
        self.reference_failure = False

    def inventory(self):
        return deepcopy(self.value)

    def check_references(self, inventory):
        if self.reference_failure:
            raise ValueError('References changed')

    def images(self):
        return self.value['images']

    def check_permissions(self, plan):
        pass

    def run(self, *args):
        self.commands.append(args)


def test_apply_only_removes_reviewed_exact_objects_and_digest(inventory):
    cloud = FakeCloud(inventory)
    plan = build_plan(inventory, now=NOW)
    result = cloud.apply(plan)
    assert result['status'] == 'completed'
    assert cloud.commands[0][0:2] == ('storage', 'rm')
    assert cloud.commands[0][2].endswith('/publication.json')
    for command in cloud.commands[:-1]:
        assert command[2].startswith(inventory['releases'][2]['destination']+'/')
        assert command[3] == '--if-generation-match=3'
        assert not any('*' in arg or arg == '--recursive' or arg == '--all-versions' for arg in command)
    assert cloud.commands[-1] == ('artifacts', 'docker', 'images', 'delete', inventory['images'][2]['uri'], '--delete-tags')


def test_reference_change_prevents_first_deletion(inventory):
    cloud = FakeCloud(inventory)
    cloud.reference_failure = True
    with pytest.raises(ValueError, match='References changed'):
        cloud.apply(build_plan(inventory, now=NOW))
    assert cloud.commands == []


def test_missing_permission_prevents_all_deletion(inventory):
    cloud = FakeCloud(inventory)
    def denied(plan):
        raise PermissionError('Missing image delete permission')
    cloud.check_permissions = denied
    with pytest.raises(PermissionError):
        cloud.apply(build_plan(inventory, now=NOW))
    assert cloud.commands == []


def test_json_projection_is_not_overridden_by_a_second_format_flag():
    cloud = object.__new__(Cloud)
    seen = []
    cloud.run = lambda *args: seen.append(args) or b'{}'
    cloud.json('run', 'services', 'list', '--format=json(metadata.name,status.traffic)')
    assert seen == [('run', 'services', 'list', '--format=json(metadata.name,status.traffic)')]


@pytest.mark.parametrize('region', ['us-east1', None])
def test_other_or_unknown_region_prevents_regional_cleanup(region):
    cloud = object.__new__(Cloud)
    cloud.scope = SCOPE
    cloud.json = lambda *args: [dict(metadata=dict(name='nfldb', labels={'cloud.googleapis.com/location':region}))]
    with pytest.raises(ValueError, match='regions'):
        cloud.services()


def test_verified_deployment_record_uses_conditional_write_and_current_traffic(tmp_path):
    image = SCOPE['repository']+'/nfldb-native@sha256:'+'1'*64
    evidence = tmp_path/'result.json'
    evidence.write_text(json.dumps(dict(status='verified', revision='nfldb-n-123-1',
                                        previous_revision='nfldb-n-122-1', image=image)))
    cloud = object.__new__(Cloud)
    cloud.scope = SCOPE
    cloud.services = lambda: [dict(metadata={'name':'nfldb'}, status=dict(traffic=[dict(percent=100,revisionName='nfldb-n-123-1')]))]
    cloud.json = lambda *args: {'status':{'imageDigest':image}}
    cloud.objects = lambda: [dict(uri=SCOPE['root']+'/retention/nfldb.json', generation='42')]
    saved = []
    class Store:
        def replace(self, uri, path, md5, expected):
            saved.append((uri, json.loads(path.read_bytes()), expected))
    cloud.store = Store()
    cloud.record_deployment(evidence)
    assert saved[0][0] == SCOPE['root']+'/retention/nfldb.json'
    assert saved[0][1]['previous_revision'] == 'nfldb-n-122-1' and saved[0][2] == '42'
    cloud.services = lambda: []
    with pytest.raises(ValueError, match='live traffic'):
        cloud.record_deployment(evidence)
    assert len(saved) == 1


def test_scope_rejects_paths_and_shell_metacharacters():
    for project, bucket in [('test-project;command', 'test-bucket'), ('test-project', 'test-bucket/native/releases')]:
        with pytest.raises(ValueError):
            scope(project, bucket)


@pytest.mark.parametrize('prior', ['valid', 'missing', 'different-current', 'same-rollback'])
def test_noop_rollback_preserves_existing_previous_revision(tmp_path, prior):
    image = SCOPE['repository']+'/nfldb-native@sha256:'+'1'*64
    revision = 'nfldb-n-123-1'
    evidence = tmp_path/'result.json'
    evidence.write_text(json.dumps(dict(status='verified', revision=revision,
                                        previous_revision=revision, image=image)))
    previous = dict(kind='native_retention_deployment', format_version=1, status='verified',
                    revision=revision, image=image, previous_revision='nfldb-n-122-1')
    if prior == 'different-current':
        previous['revision'] = 'nfldb-n-121-1'
    if prior == 'same-rollback':
        previous['previous_revision'] = revision
    uri = SCOPE['root']+'/retention/nfldb.json'
    cloud = object.__new__(Cloud)
    cloud.scope = SCOPE
    cloud.services = lambda: [dict(metadata={'name':'nfldb'}, status=dict(traffic=[dict(percent=100,revisionName=revision)]))]
    cloud.json = lambda *args: {'status':{'imageDigest':image}}
    cloud.objects = lambda: [] if prior == 'missing' else [dict(uri=uri, generation='42')]
    writes = []
    class Store:
        def read(self, target, version):
            assert (target, version) == (uri, '42')
            return json.dumps(previous).encode()
        def replace(self, *args):
            writes.append(args)
    cloud.store = Store()
    if prior == 'valid':
        assert cloud.record_deployment(evidence)['status'] == 'unchanged'
    else:
        with pytest.raises(ValueError, match='no-op rollback'):
            cloud.record_deployment(evidence)
    assert writes == []


def test_registry_reads_only_digest_verified_manifest_and_config():
    release = 'b'*64
    config = json.dumps({'config':{'Labels':{'nfldb.release.sha256':release}}}).encode()
    config_digest = 'sha256:'+hashlib.sha256(config).hexdigest()
    manifest = json.dumps({'config':{'digest':config_digest}}).encode()
    manifest_digest = 'sha256:'+hashlib.sha256(manifest).hexdigest()
    seen = []
    def respond(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=config if '/blobs/' in str(request.url) else manifest)
    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=False) as client:
        assert image_release(client, SCOPE['repository']+'/nfldb-native@'+manifest_digest) == release
    assert len(seen)==2 and all(url.startswith('https://us-central1-docker.pkg.dev/v2/test-project/nfldb/nfldb-native/') for url in seen)
    assert not any('/layers/' in url for url in seen)
    with httpx.Client(transport=httpx.MockTransport(lambda _:httpx.Response(200, content=b'{}'))) as client:
        with pytest.raises(ValueError, match='immutable digest'):
            image_release(client, SCOPE['repository']+'/nfldb-native@'+manifest_digest)


def test_apply_cli_requires_the_coordinated_workflow(monkeypatch, tmp_path):
    from jobs.retention import main
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    monkeypatch.delenv('NFL_RETENTION_LOCKED', raising=False)
    with pytest.raises(ValueError, match='coordinated GitHub'):
        main(['--project','test-project','--bucket','test-bucket','apply','--plan',str(tmp_path/'missing.json')])


def test_inventory_refuses_missing_production_selection():
    cloud = object.__new__(Cloud)
    cloud.scope = SCOPE
    cloud.objects = lambda: []
    cloud.services = lambda: []
    cloud.images = lambda: []
    with pytest.raises(ValueError, match='Production selection is missing'):
        cloud.inventory()


def test_registry_redirect_is_not_followed():
    seen = []
    def redirect(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={'Location':'https://unrelated.example/collect'})
    with httpx.Client(transport=httpx.MockTransport(redirect), follow_redirects=False) as client:
        with pytest.raises(httpx.HTTPStatusError):
            image_release(client, SCOPE['repository']+'/nfldb-native@sha256:'+'1'*64)
    assert len(seen)==1 and 'unrelated.example' not in seen[0]
