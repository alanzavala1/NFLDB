"""Exact code revisions reviewed as equivalent to an existing validation policy.

The fingerprint also includes orchestration and source URLs. Aliases keep
existing releases readable for reviewed changes that preserve their validation
rules. Any further fingerprinted code change produces its own revision.
"""


EQUIVALENT_REVISIONS = {
    # Share player comparison reads with the desktop worker, import numpy only
    # for offline preparation and break WPA leader ties by player ID; validated
    # values, admission rules and the release format are unchanged.
    'a00947fd724b3f6aef27a74e1180b3ffab0cbe96730ea5809f98f8f73e35f178':
        'dbe0289c31365fd54a81fdf21adc15928588b95871d2c33cee507afb1c3252cf',
    # Store the FTN file the capture downloaded instead of downloading it again,
    # and recapture when FTN changes. Unchanged upstream files give identical
    # rows; the stored-charting check, admission rules and release format remain.
    'e7ec887daf4d25e29341d6745a91c4f8ba8a5b3f1223767fd6f75a8ac3af63e7':
        'dbe0289c31365fd54a81fdf21adc15928588b95871d2c33cee507afb1c3252cf',
    # Share validated credit preparation within one replay; every view's source,
    # statistical and release checks and all stored formats remain unchanged.
    '68776548886b3ad675b61a8383fce7697d424e138f0b73de7d6f53d999439852':
        'bd0e87b14c8e4fa07df493830a4e0d71dc32d797aaedfc1a37297a31b9dfb846',
    # Defer duplicate composition replay; final source/statistical/API checks
    # and the release format remain unchanged.
    'd3aa14dcbe11686ca78775f877e9b3e2c1ba1c6bbe4b045d92195278f1c8f184':
        'bd0e87b14c8e4fa07df493830a4e0d71dc32d797aaedfc1a37297a31b9dfb846',
    # Add stage timings; calculations, admission and release checks are unchanged.
    '41dfa54aa9fc8d6100b9a436140c2001884db3104af2ea0bbd92b4df6f122a97':
        'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4',
    # Compact prepared candidates before running the unchanged release validator.
    'c5bf63ff84635cc7b45baf435e4825b48090b6d36a855cc2dd1733af45389036':
        'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4',
    # Add bounded count diagnostics; all admission rules are unchanged.
    'bba9a803b44729a290bfc44cc45b11662c4f76098f2d296473a21599f7bbe872':
        'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4',
    # Defer duplicate preparation checks to the locked release validator.
    '107fc06fd1fe6b117a05d286951ef99824b5f4fb62ad3157c13f1c714229b372':
        'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4',
    # Move schedule downloads to nflverse; stored-data validation is unchanged.
    '46849ffdde86d97fb4f238020f1f3a1e028dfa384eb26bef2255e647bc351c6b':
        'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4',
}


def compatible_revision(code_revision):
    return EQUIVALENT_REVISIONS.get(code_revision, code_revision)


PRE_SEASONAL_POLICY_REVISION = 'f72611443cf21bba4fc9ecec485459304b10e6094c4997339747b4ac16ef7ef4'
SEASONAL_POLICY_REVISION = 'bd0e87b14c8e4fa07df493830a4e0d71dc32d797aaedfc1a37297a31b9dfb846'
EVIDENCE_POLICY_REVISION = 'dbe0289c31365fd54a81fdf21adc15928588b95871d2c33cee507afb1c3252cf'

# Older releases remain readable, but their reports carry no reusable evidence.
READ_COMPATIBILITY = {
    SEASONAL_POLICY_REVISION: frozenset({PRE_SEASONAL_POLICY_REVISION}),
    EVIDENCE_POLICY_REVISION: frozenset({PRE_SEASONAL_POLICY_REVISION, SEASONAL_POLICY_REVISION}),
}


def can_read_revision(stored_revision, reader_revision):
    return isinstance(stored_revision, str) and (
        stored_revision == reader_revision
        or stored_revision in READ_COMPATIBILITY.get(reader_revision, ())
    )
