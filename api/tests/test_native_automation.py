"""Refresh orchestration preserves verified inputs and stops on any failed stage."""
import json
from pathlib import Path
import shutil
import subprocess

import pandas as pd
import pytest

from automation import native_refresh, refresh_plan
from pipeline import releases as native
from publication import downloads
from tests.test_publication_selection import prepared, case, captures, bundle, release_case, choose


@pytest.fixture
def refresh_case(prepared, tmp_path):
    selected = choose(prepared)
    store = prepared[0][3]
    plan = refresh_plan.plan_refresh(selected['pointer'], store, season=2024,
                                    observe=lambda _: {'pbp_rds':'fresh'})
    plan_path = tmp_path/'plan.json'
    refresh_plan.write_record(plan_path, plan)
    download = tmp_path/'download'
    downloads.download_selected(selected['pointer'], download, store, include_captures=True, log=lambda _:None)
    rscript, library = tmp_path/'Rscript', tmp_path/'library'
    rscript.write_text('fixture')
    library.mkdir()
    calls = []
    def run(module, *arguments):
        calls.append((module,tuple(str(item) for item in arguments)))
        args = [str(item) for item in arguments]
        if module == 'jobs.refresh':
            shutil.copytree(download/'release', Path(args[args.index('--release')+1]))
        elif module == 'jobs.captures':
            shutil.copyfile(download/'captures.zip', args[args.index('--output')+1])
    options = dict(rscript=rscript,library=library,run=run,log=lambda _:None)
    return plan_path, download, tmp_path/'work', options, calls, store


def test_plan_reads_only_small_metadata_and_records_original_selection(prepared):
    selected = choose(prepared)
    store = prepared[0][3]
    store.events.clear()
    result = refresh_plan.plan_refresh(selected['pointer'],store,season=2024,
                                      observe=lambda _: {'source':'acknowledged'})
    assert result['selection'] == selected and result['changed'] is False
    assert not any(event[0] in ('download','replace','create') for event in store.events)
    assert not any(event[0]=='read' and event[1].endswith(('/nfl.duckdb','/captures.zip')) for event in store.events)


def test_bootstrap_can_plan_and_download_a_selected_previous_policy_release(case, tmp_path, monkeypatch):
    from publication import selection
    from tests.test_publication import publish
    from tests.test_publication_selection import SelectedStore, POINTER

    previous = 'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4'
    marker = case[0] / 'release.json'
    value = json.loads(marker.read_bytes())
    marker.write_text(json.dumps({**value, 'validation_code_sha256': previous}))
    store = SelectedStore()
    # Publish and select as the previous reader, then bootstrap with current code.
    with monkeypatch.context() as old:
        old.setattr(native, 'validation_revision', lambda: previous)
        published = publish((*case[:3], store))
        selected = selection.select_release(POINTER, published['destination'], store,
            expected_generation='0', manifest_generation=published['manifest_generation'],
            manifest_sha256=published['manifest_sha256'])
    original = dict(store.objects)
    store.events.clear()
    plan = refresh_plan.plan_refresh(POINTER, store, season=2024, force=True,
                                    observe=lambda _: {'source': 'acknowledged'})
    assert plan['forced'] and plan['changed'] and plan['moved'] == []
    assert plan['validation_code_sha256'] == native.validation_revision() != previous
    assert plan['publication']['publication']['validation_code_sha256'] == previous
    assert not any(event[0] in ('create', 'replace', 'download') for event in store.events)
    target = tmp_path / 'bootstrap-download'
    receipt = downloads.download_selected(POINTER, target, store, include_captures=True,
        pointer_generation=selected['pointer_generation'], pointer_sha256=selected['pointer_sha256'], log=lambda _: None)
    assert receipt['publication'] == plan['publication']
    assert native.verify_release(target / 'release')['validation_code_sha256'] == previous
    assert store.objects == original


def test_plan_discovers_latest_season_from_nflverse_schedule(prepared, monkeypatch):
    from jobs import refresh

    selected = choose(prepared)
    observed = []

    def read(url, *, usecols):
        assert url == 'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv'
        assert usecols == ['season']
        return pd.DataFrame({'season': [2024, 2025, 2023]})

    def observe(year):
        observed.append(year)
        return {'pbp_rds': 'fresh'}

    monkeypatch.setattr(refresh.pd, 'read_csv', read)
    result = refresh_plan.plan_refresh(selected['pointer'], prepared[0][3], observe=observe)
    assert result['season'] == 2025 and result['changed'] is True
    assert observed == [2025]


def test_plan_distinguishes_changed_unpublished_and_forced_sources(prepared):
    selected = choose(prepared)
    store = prepared[0][3]
    observed = lambda _: {'source':'acknowledged','unpublished':None,'pbp_rds':'new'}
    result = refresh_plan.plan_refresh(selected['pointer'],store,season=2024,observe=observed)
    assert result['changed'] is True and result['moved'] == ['pbp_rds']
    forced = refresh_plan.plan_refresh(selected['pointer'],store,season=2024,force=True,
                                      observe=lambda _: {'source':'acknowledged'})
    assert forced['changed'] is True and forced['moved'] == [] and forced['forced'] is True


@pytest.mark.parametrize('published', [
    frozenset(), frozenset({'pbp_rds'}), frozenset({'pbp_rds', 'playstats'}),
    frozenset(native_refresh.CORE_ASSETS),
])
def test_game_day_checks_wait_for_an_entire_core_batch(prepared, published):
    selected = choose(prepared)
    def observe(_):
        return {'source': 'supplemental change', **{key: 'new' if key in published else None
                                                   for key in native_refresh.CORE_ASSETS}}
    plan = refresh_plan.plan_refresh(selected['pointer'], prepared[0][3], season=2024,
                                    after_games=True, observe=observe)
    assert plan['changed'] is (published == set(native_refresh.CORE_ASSETS))
    assert plan['after_games'] is True


def test_preparation_reuses_jobs_and_finishes_only_after_bundle_and_archive_checks(refresh_case):
    plan,download,work,options,calls,_ = refresh_case
    before = native.digest(download/'release/nfl.duckdb')
    messages = []
    result = native_refresh.prepare_refresh(plan,download,work,**dict(options,log=messages.append))
    assert [module for module,_ in calls] == ['jobs.capture_core','jobs.passing_preview','jobs.refresh_inputs',
                                             'jobs.refresh','jobs.captures']
    assert '--dimensions' not in calls[1][1]  # Ordinary exporter defaults to every view.
    assert result['seasons'] == [2024] and result['kind'] == 'native_refresh_ready'
    assert json.loads((work/'refresh.json').read_bytes()) == result
    assert native.digest(download/'release/nfl.duckdb') == before
    from automation.timing import PREFIX
    timings = [json.loads(message.removeprefix(PREFIX)) for message in messages if message.startswith(PREFIX)]
    completed = [record for record in timings if record['status'] == 'completed']
    assert len(completed) == 11
    assert all(record['elapsed_seconds'] >= 0 for record in completed)
    assert completed[-1]['stage'] == 'Fingerprint completed outputs'


@pytest.mark.parametrize('scenario', ['unchanged', 'moved-since-plan', 'missing-proof', 'missing-version',
                                     'forced', 'audit', 'rebuild', 'core-changed', 'ftn-changed'])
def test_reuse_captures_only_when_routine_supplemental_update_has_stable_core(refresh_case, monkeypatch, scenario):
    plan_path, download, work, options, calls, _ = refresh_case
    plan = json.loads(plan_path.read_bytes())
    versions = dict.fromkeys(native_refresh.CORE_ASSETS, 'saved')
    plan.update(moved=['ngs_passing'], observed_versions=dict(versions))
    saved = dict(versions)
    latest = dict(versions)
    if scenario == 'moved-since-plan':
        latest['pbp_rds'] = 'new'
    elif scenario == 'missing-proof':
        saved = {}
    elif scenario == 'missing-version':
        del plan['observed_versions']['playstats']
    elif scenario == 'forced':
        plan['forced'] = True
    elif scenario in ('audit', 'rebuild'):
        plan['mode'] = scenario
    elif scenario == 'core-changed':
        plan['moved'].append('weekly_rds')
    elif scenario == 'ftn-changed':
        plan['moved'].append('ftn')
    plan_path.write_text(json.dumps(plan))
    monkeypatch.setattr(native_refresh, 'capture_versions', lambda _, years: {years[0]: saved})
    monkeypatch.setattr(native_refresh, 'observe_core_assets', lambda _: latest)
    monkeypatch.setattr(native_refresh, 'asset_version', lambda stamp: stamp)

    result = native_refresh.prepare_refresh(plan_path, download, work, **options)
    assert result['reused_captures'] is (scenario == 'unchanged')
    if scenario == 'unchanged':
        assert [name for name, _ in calls] == ['jobs.refresh']
        assert native.digest(work/'captures.zip') == native.digest(download/'captures.zip')
    else:
        assert [name for name, _ in calls] == ['jobs.capture_core', 'jobs.passing_preview',
                                               'jobs.refresh_inputs', 'jobs.refresh', 'jobs.captures']


@pytest.mark.parametrize('module',['jobs.capture_core','jobs.passing_preview','jobs.refresh_inputs',
                                  'jobs.refresh','jobs.captures'])
def test_failed_stages_leave_diagnostics_but_no_ready_marker(refresh_case,module):
    plan,download,work,options,calls,_ = refresh_case
    original = options['run']
    def fail(name,*args):
        if name == module:
            (work/'failure.txt').write_text(name)
            raise subprocess.CalledProcessError(1,[name])
        original(name,*args)
    messages = []
    with pytest.raises(subprocess.CalledProcessError):
        native_refresh.prepare_refresh(plan,download,work,**dict(options,run=fail,log=messages.append))
    assert not (work/'refresh.json').exists() and (work/'failure.txt').read_text() == module
    assert native.verify_release(download/'release')
    from automation.timing import PREFIX
    timings = [json.loads(message.removeprefix(PREFIX)) for message in messages if message.startswith(PREFIX)]
    assert timings[-1]['status'] == 'failed'


@pytest.mark.parametrize('relative',['release/nfl.duckdb','release/watermarks.json','captures.zip'])
def test_corrupt_download_stops_before_r_or_workspace_creation(refresh_case,relative):
    plan,download,work,options,calls,_ = refresh_case
    (download/relative).write_bytes(b'changed')
    with pytest.raises(ValueError,match='differs'):
        native_refresh.prepare_refresh(plan,download,work,**options)
    assert not work.exists() and not calls


def test_existing_workspace_is_preserved_without_running_any_stage(refresh_case):
    plan,download,work,options,calls,_ = refresh_case
    work.mkdir()
    (work/'keep').write_text('original')
    with pytest.raises(FileExistsError):
        native_refresh.prepare_refresh(plan,download,work,**options)
    assert (work/'keep').read_text() == 'original' and not calls


def test_changed_input_receipt_before_completion_is_rejected(refresh_case):
    plan,download,work,options,_,_ = refresh_case
    original = options['run']
    def change(module,*args):
        original(module,*args)
        if module == 'jobs.captures':
            receipt = download/'download.json'
            receipt.write_bytes(receipt.read_bytes()+b'\n')
    with pytest.raises(ValueError,match='changed during'):
        native_refresh.prepare_refresh(plan,download,work,**dict(options,run=change))
    assert not (work/'refresh.json').exists()


def test_missing_new_season_in_validation_report_cannot_finish(refresh_case):
    plan,download,work,options,_,_ = refresh_case
    value = json.loads(plan.read_bytes())
    value['season'] = 2025
    plan.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='coverage'):
        native_refresh.prepare_refresh(plan,download,work,**options)
    assert not (work/'refresh.json').exists()


@pytest.mark.parametrize('fault', ['missing-captures', 'wrong-selection', 'no-change', 'policy-changed'])
def test_incompatible_or_unnecessary_runs_stop_before_any_worker(refresh_case, fault):
    plan,download,work,options,calls,_ = refresh_case
    if fault == 'missing-captures':
        path = download/'download.json'
        value = json.loads(path.read_bytes())
        value['includes_captures'] = False
    else:
        path = plan
        value = json.loads(path.read_bytes())
        if fault == 'wrong-selection': value['selection']['pointer_generation'] = '999999'
        if fault == 'no-change': value['changed'] = False
        if fault == 'policy-changed': value['validation_code_sha256'] = '0'*64
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        native_refresh.prepare_refresh(plan,download,work,**options)
    assert not work.exists() and not calls
