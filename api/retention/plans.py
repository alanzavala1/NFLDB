"""Build explicit cleanup inventories without downloading database payloads."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

from publication.gcs import generation
from publication.releases import PAYLOADS


PACKAGE_NAMES = {'nfldb', 'nfldb-native'}
RELEASE_FILES = {'reservation.json', 'publication.json', *PAYLOADS}


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Retention timestamps must include a timezone')
    return result.astimezone(timezone.utc)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def _release(objects, marker):
    """Unknown, incomplete or replaced bundles stay outside automatic deletion."""
    if marker.get('kind') != 'native_nfl_publication' or marker.get('format_version') != 1:
        raise ValueError('Unsupported publication')
    destination = marker['destination']
    actual = {obj['uri'].rsplit('/', 1)[1]: obj for obj in objects}
    if set(actual) != RELEASE_FILES or set(marker['files']) != set(PAYLOADS):
        raise ValueError('Unexpected or incomplete release inventory')
    for name, record in marker['files'].items():
        obj = actual[name]
        if (obj['generation'] != generation(record['generation'])
                or obj['bytes'] != record['bytes'] or obj['md5'] != record['md5']):
            raise ValueError('Publication differs from stored objects')
    if any(obj['uri'] != destination+'/'+name for name, obj in actual.items()):
        raise ValueError('Release object escaped its publication')
    digest = marker['files']['release.json']['sha256']
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Invalid release digest')
    return digest


def build_plan(inventory, *, now=None, keep_count=3, minimum_age_days=7):
    if type(keep_count) is not int or keep_count < 2:
        raise ValueError('Keep at least two recent versions')
    if type(minimum_age_days) is not int or minimum_age_days < 1:
        raise ValueError('Minimum deletion age must be at least one day')
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=minimum_age_days)
    images = inventory['images']
    by_image = {image['uri']: image for image in images}
    if len(by_image) != len(images):
        raise ValueError('Duplicate image identities')
    reasons = {uri: [] for uri in by_image}
    blockers, warnings = [], []

    for service in inventory['services']:
        refs = service['revisions']
        receipt = service.get('deployment')
        active = set(service['traffic'])
        if (not receipt or receipt.get('status') != 'verified'
                or receipt.get('revision') not in service['serving']
                or receipt.get('image') != refs.get(receipt.get('revision'))
                or not isinstance(receipt.get('previous_revision'), str)
                or receipt.get('previous_revision') == receipt.get('revision')):
            blockers.append('Invalid or missing verified deployment record: '+service['name'])
        else:
            active.add(receipt['previous_revision'])
        # Preview still protects all serving/tagged revisions if its receipt is absent.
        for revision in active - {''}:
            image = refs.get(revision)
            if not image:
                blockers.append('Missing referenced revision: '+revision)
            elif image not in reasons:
                blockers.append('Referenced image is missing from this repository: '+image)
            else:
                reasons[image].append('Cloud Run reference: '+revision)

    packages = sorted({image['package'] for image in images})
    for package in packages:
        versions = sorted((i for i in images if i['package'] == package),
                          key=lambda i: (i['created_at'], i['uri']), reverse=True)
        for image in versions[:keep_count]:
            reasons[image['uri']].append('Recent image')
    for image in images:
        if timestamp(image['created_at']) >= cutoff:
            reasons[image['uri']].append('Younger than minimum age')
        if image['package'].rsplit('/', 1)[-1] not in PACKAGE_NAMES:
            reasons[image['uri']].append('Unmanaged image package')
        if any(tag.startswith(('keep-', 'retention-')) for tag in image['tags']):
            reasons[image['uri']].append('Explicit keep tag')

    kept_images = [dict(image, reasons=reasons[image['uri']]) for image in images if reasons[image['uri']]]
    delete_images = [image for image in images if not reasons[image['uri']]]
    all_digests, kept_digests = set(), set()
    for image in images:
        digest = image.get('release_sha256')
        if digest:
            if not re.fullmatch('[0-9a-f]{64}', digest):
                raise ValueError('Invalid image release identity')
            all_digests.add(digest)
            if reasons[image['uri']]:
                kept_digests.add(digest)
        elif reasons[image['uri']] and image['package'].endswith('/nfldb-native'):
            blockers.append('Retained native image has no immutable release identity: '+image['uri'])

    selected = {pointer['destination'] for pointer in inventory['pointers']}
    bundles = inventory['releases']
    known = {bundle['destination'] for bundle in bundles}
    managed_root = inventory['scope']['root']+'/releases/'
    if any(dest.startswith(managed_root) and dest not in known for dest in selected):
        blockers.append('A selected managed release is absent from the inventory')
    recent = {b['destination'] for b in sorted(bundles, key=lambda b: (b['created_at'], b['destination']),
                                              reverse=True)[:keep_count]}
    kept_releases, delete_releases = [], []
    for bundle in bundles:
        why = []
        digest = None
        if bundle['destination'] in selected:
            why.append('Selected release')
        if bundle['destination'] in recent:
            why.append('Recent release')
        if any(timestamp(obj['created_at']) >= cutoff for obj in bundle['objects']):
            why.append('Contains an object younger than minimum age')
        if any(obj.get('storage_class', 'STANDARD') != 'STANDARD' for obj in bundle['objects']):
            why.append('Non-Standard storage; review minimum-duration charges')
        try:
            digest = _release(bundle['objects'], bundle['publication'])
            if digest in kept_digests:
                why.append('Retained image uses this release')
            if digest not in all_digests:
                why.append('No recognized image association; manual review required')
        except (KeyError, TypeError, ValueError) as error:
            why.append('Unverified bundle: '+str(error))
            if bundle['destination'] in selected:
                blockers.append('Selected release cannot be verified: '+bundle['destination'])
        entry = dict(bundle, reasons=why, release_sha256=digest)
        if any(reason.startswith(('Unverified bundle', 'No recognized image')) for reason in why):
            warnings.append('Manual review: '+bundle['destination'])
        # Publication bytes stay in the fingerprinted inventory, not the deletion list.
        entry.pop('publication', None)
        (kept_releases if why else delete_releases).append(entry)

    objects = [obj for bundle in delete_releases for obj in bundle['objects']]
    return dict(format_version=1, kind='native_retention_plan', created_at=now.isoformat(),
                scope=inventory['scope'], policy=dict(keep_count=keep_count, minimum_age_days=minimum_age_days),
                inventory_sha256=fingerprint(inventory), blockers=sorted(set(blockers)), warnings=warnings,
                keep=dict(images=kept_images, releases=kept_releases),
                delete=dict(images=delete_images, releases=delete_releases),
                summary=dict(delete_images=len(delete_images), delete_releases=len(delete_releases),
                             delete_objects=len(objects), object_bytes=sum(o['bytes'] for o in objects),
                             keep_images=len(kept_images), keep_releases=len(kept_releases),
                             retained_object_bytes=sum(o['bytes'] for b in kept_releases for o in b['objects']),
                             image_manifest_bytes=sum(i['bytes'] for i in delete_images)))


def validate_plan(plan, inventory, *, now=None):
    now = now or datetime.now(timezone.utc)
    created = timestamp(plan['created_at'])
    if created > now or now-created > timedelta(hours=6):
        raise ValueError('Create a fresh cleanup preview (maximum age: six hours)')
    expected = build_plan(inventory, now=created, **plan['policy'])
    if plan != expected:
        raise ValueError('Cleanup plan or cloud references changed; create a new preview')
    if expected['blockers']:
        raise ValueError('Resolve cleanup blockers before deleting anything')
    return expected
