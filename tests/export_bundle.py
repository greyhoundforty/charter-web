"""Fictional exports in the shape the macOS Charter app writes (Charter/Services/ExportModels.swift)."""
import copy
import json

EXPORT_DATE = '2026-12-14T14:34:30Z'


def project(name='Acme Corp', **overrides):
    """A complete fictional project: every field the exporter can write."""
    base = dict(
        name=name, accountName='Acme Corp', opportunityID='OPP-1001', stage='Refine', isPOC=True, isStarred=True,
        estimatedValueCents=12500000, targetCloseDate='2027-03-31T00:00:00Z', tags=['powervs', 'vpc'],
        iscOpportunityLink='https://isc.example.org/opp/1001', gtmNavAccountLink='https://gtm.example.org/acme',
        oneDriveFolderLink='https://onedrive.example.org/acme',
        contacts=[dict(name='Sam Rivera', title='CTO', email='sam@acme.example.org', type='External'),
                  dict(name='Lee Chen', title=None, email=None, type='Internal')],
        tasks=[
            dict(title='Collect inventory', isCompleted=False, createdAt='2026-11-02T08:00:00Z'),
            dict(title='Send SOW', isCompleted=True, createdAt='2026-11-03T09:00:00Z',
                 completedAt='2026-11-10T16:30:00Z'),
            dict(title='Map workloads', isCompleted=False, createdAt='2026-11-04T09:00:00Z', sectionName='Mapping',
                 sortOrder=2),
        ],
        notes=[dict(title='Kickoff call', content='Agreed scope.\n\n- Phase one covers two clusters',
                    createdAt='2026-11-02T15:00:00Z'),
               dict(title=None, content='A loose thought', createdAt='2026-11-05T10:30:00Z')],
        engagements=[
            dict(date='2026-11-12T18:00:00Z', summary='Reviewed the design with the team.',
                 contactNames=['Sam Rivera'], kind='external', status='held', title='Design review'),
            dict(date='2027-01-12T15:00:00Z', summary='Weekly status call', contactNames=[], kind='external',
                 status='scheduled', title=None),
            dict(date='2026-11-20T15:00:00Z', summary='Called off', contactNames=[], kind='internal',
                 status='cancelled', title='Sync'),
        ],
        checkpoints=[dict(title='Proposal delivered', stage='Proposal', sortOrder=0, isCompleted=False),
                     dict(title='Discovery done', stage='Discovery', sortOrder=1, isCompleted=True,
                          completedAt='2026-11-01T12:00:00Z')],
        appliedPlaybooks=[dict(motionID='vmware-exit', moduleIDs=['inventory', 'bom'], intakeText='Client wants out.',
                               extractionPath='keyword', appliedAt='2026-11-02T08:00:00Z')],
    )
    base.update(copy.deepcopy(overrides))
    return base


def bundle(*projects, version='1', exported=EXPORT_DATE) -> bytes:
    doc = dict(exportVersion=version, exportDate=exported, projects=list(projects))
    return json.dumps(doc).encode()
