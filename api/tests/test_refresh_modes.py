"""Routine reuse, full audit and complete analytics rebuild remain distinct."""
import json
from pathlib import Path

import duckdb
import pytest

from automation import refresh_plan, native_refresh
from pipeline import refresh_release
from tests.test_native_automation import refresh_case
from tests.test_publication_selection import prepared, choose, case, captures, bundle, release_case


@pytest.mark.parametrize('mode,changed', [('routine', False), ('audit', True), ('rebuild', True)])
def test_unchanged_sources_skip_only_routine_runs(prepared, mode, changed):
    selected = choose(prepared)
    plan = refresh_plan.plan_refresh(selected['pointer'], prepared[0][3], season=2024,
        observe=lambda _: {'source': 'acknowledged'}, mode=mode)
    assert plan['mode'] == mode and plan['changed'] is changed and not plan['forced']


@pytest.mark.parametrize('mode', ['routine', 'audit', 'rebuild'])
def test_modes_select_the_intended_analytics_and_validation_scope(tmp_path, monkeypatch, mode):
    source, candidate = tmp_path/'old.duckdb', tmp_path/'candidate.duckdb'
    prepared, validated = [], []
    def prepare(*args, **kwargs):
        prepared.append(kwargs)
        with duckdb.connect(str(candidate)) as conn:
            conn.execute('CREATE TABLE sentinel AS SELECT 1 AS value')
        return candidate
    monkeypatch.setattr(refresh_release, 'prepare_candidate', prepare)
    monkeypatch.setattr(refresh_release, 'check_preparation', lambda *args: dict(source_outcomes=[]))
    monkeypatch.setattr(refresh_release, 'capture_versions', lambda *args: {2026: {}})
    def release(*args, **kwargs):
        validated.append(kwargs)
        return {'kind': 'test-release'}
    monkeypatch.setattr(refresh_release, 'create_release', release)
    refresh_release.prepare_refresh_release(source, candidate, tmp_path/'release', [2026],
        core_inputs=tmp_path/'core', passing_inputs=tmp_path/'passing', previous_watermarks={},
        observe=lambda _: {}, mode=mode, previous_release=tmp_path/'base', log=lambda _:None)
    assert prepared[0].get('rebuild_all_analytics', False) is (mode == 'rebuild')
    assert prepared[0].get('incremental_analytics', False) is (mode != 'rebuild')
    assert validated[0]['record_evidence'] is True
    assert validated[0]['previous_release'] == tmp_path/'base'
    assert validated[0]['forced'] == [2026]
    assert validated[0]['full_replay'] is (mode != 'routine')


def test_audit_forwards_mode_to_release_preparation(refresh_case):
    plan_path, download, work, options, calls, _ = refresh_case
    plan = json.loads(plan_path.read_bytes())
    plan['mode'] = 'audit'
    plan_path.write_text(json.dumps(plan))
    native_refresh.prepare_refresh(plan_path, download, work, **options)
    refresh = next(args for name, args in calls if name == 'jobs.refresh')
    assert refresh[refresh.index('--mode')+1] == 'audit'
    assert '--previous-release' in refresh


def test_weekly_audit_does_not_duplicate_a_routine_run_on_thursday():
    workflow = (Path(__file__).resolve().parents[2]/'.github/workflows/refresh-native.yml').read_text()
    assert "cron: '0 9 * * 0-3,5-6'" in workflow and "cron: '0 9 * * 4'" in workflow
    assert "cron: '0 9 * * *'" not in workflow
    assert 'options: [routine, audit, rebuild]' in workflow
