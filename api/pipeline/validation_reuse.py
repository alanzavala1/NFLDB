"""Reuse seasonal source replay only from an intact, previously validated release."""
from copy import deepcopy

from pipeline import validation_evidence as evidence
from pipeline.validation import SnapshotValidationError


SCOPE = 'seasonal_receiving_passing_source_replay'
CATEGORIES = ('receiving', 'passing')


def previous_receipts(directory):
    from pipeline.releases import verified_report

    if directory is None:
        return {}
    saved = verified_report(directory).get('validation_evidence', {})
    if (not isinstance(saved, dict) or type(saved.get('format_version')) is not int
            or saved['format_version'] != 1 or saved.get('scope') != SCOPE
            or not isinstance(saved.get('seasons'), dict)):
        return {}
    return saved['seasons']


class ValidationReuse:
    """A single read-only validation invocation; no builder state grants reuse."""

    def __init__(self, conn, core, passing, *, previous_release=None, forced=(), audit=False, log=lambda _: None):
        self.conn, self.core, self.passing = conn, core, passing
        self.previous = previous_receipts(previous_release)
        self.policy = evidence.policy_identity()
        self.forced, self.audit, self.log = set(forced), audit, log
        self.current, self.results = {}, {}
        self.reused = {name: [] for name in CATEGORIES}
        self.replayed = {name: [] for name in CATEGORIES}

    def _identity(self, season):
        return evidence.identity(dict(policy=self.policy,
            database=evidence.database_identity(self.conn, season),
            sources=evidence.source_identity(self.core, self.passing, season),
            legacy=evidence.legacy_bindings(self.conn, self.core, self.passing, season)))

    def lookup(self, category, season):
        if category not in CATEGORIES:
            raise ValueError('Unsupported validation category')
        if season not in self.current:
            self.current[season] = self._identity(season)
            self.results[season] = {}
        saved = self.previous.get(str(season))
        eligible = (not self.audit and season not in self.forced and isinstance(saved, dict)
                    and saved.get('identity') == self.current[season]
                    and isinstance(saved.get('results'), dict)
                    and set(saved['results']) == set(CATEGORIES)
                    and all(isinstance(saved['results'][name], dict) for name in CATEGORIES))
        if not eligible:
            return None
        result = deepcopy(saved['results'][category])
        self.results[season][category] = result
        self.reused[category].append(season)
        self.log(f'{category.title()}[{season}]: previous source replay reused; exact evidence unchanged')
        return deepcopy(result)

    def record(self, category, season, result):
        if category not in CATEGORIES or season not in self.current or not isinstance(result, dict):
            raise ValueError('Record a completed source replay after its initial identity check')
        self.results[season][category] = deepcopy(result)
        self.replayed[category].append(season)

    def seal(self, seasons):
        """Call only after all database and HTTP checks pass; recheck identity."""
        if (set(seasons) != set(self.results) or evidence.policy_identity() != self.policy
                or any(set(self.results[year]) != set(CATEGORIES) for year in seasons)):
            raise SnapshotValidationError('Incomplete or changed seasonal validation evidence')
        for year in seasons:
            if self._identity(year) != self.current[year]:
                raise SnapshotValidationError(f'Validation inputs or results changed for {year}')
        return dict(format_version=1, scope=SCOPE,
            seasons={str(year): dict(identity=self.current[year], results=self.results[year]) for year in seasons},
            replayed_seasons=self.replayed, reused_seasons=self.reused)
