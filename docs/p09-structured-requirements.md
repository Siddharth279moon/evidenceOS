# P09 structured requirements and review

P09 extracts only bounded, explicit English `must` and `shall` statements from the active P05
extraction run. PDF evidence is located by a page and exact character span; DOCX evidence uses an
extraction block, structural path, and exact span without inventing a page number. The extractor
accepts one explicit recognized quantity per statement, preserves its source spelling, and uses
controlled `Decimal` conversions. Multiple quantities remain unnormalized and need review. This
conservative path can miss valid requirements; it does not infer missing values, scope, or roles.

An editor may configure up to 100 project terminology aliases before extraction. Keys are
case-folded; the source text remains unchanged. Aliases freeze once the project has requirements
so a later dictionary change cannot silently rewrite existing canonical names. Extraction keys
identify the active run, source, and span; rerunning the same run replays the same rows. A new
extraction run creates distinct proposals. Exports mark evidence from a superseded run or an older
document version as `stale`, even if an earlier review approved it.

Requirements keep raw text/value/unit alongside canonical quantity and unit. Reconciliation checks
only records in the same tenant and project with the same canonical name and subject. Different
component scopes are alternatives; incompatible same-scope values are conflicts. Unknown units or
missing quantities remain incomplete or need review. No source is automatically chosen as correct.

Reviewers may edit, approve, or reject. Edits and rejections require a reason. Each event stores
before and after state and the previous event identifier. A row lock plus expected previous event
rejects stale concurrent decisions. The database rejects direct review-event update and delete.
Effective state is recomputed from the event chain; approval after edit retains the edited value.
Editors and viewers cannot submit review decisions under the existing role matrix.

## API

- `PUT /projects/{project_id}/requirement-aliases`: configure the controlled dictionary.
- `POST /projects/{project_id}/document-versions/{version_id}/requirements/extract`: idempotent
  bounded extraction from the active P05 run.
- `POST /projects/{project_id}/requirements`: evidence-validated human proposal.
- `GET /projects/{project_id}/requirements`: paginated list, at most 100 per page.
- `GET /requirements/{requirement_id}`: evidence, effective review, and reconciliation detail.
- `GET /projects/{project_id}/requirements/reconciliation?canonical_name=...`: includes the
  `not_specified` state when no source exists.
- `POST /requirements/{requirement_id}/reviews`: decision with expected previous event ID.
- `GET /projects/{project_id}/requirements/export?format=json|csv`: at most 10,000 records.

All routes authenticate and authorize by project. Cross-tenant IDs receive the established
non-disclosing not-found response. JSON and CSV export both include `review_state`,
`reconciliation_state`, `validation_state`, `source_current`, and `export_status`. `export_status`
distinguishes stale, conflict, incomplete, rejected, approved, and unreviewed rows. CSV cells
starting with spreadsheet formula characters are forced to text. An export over 10,000 records
fails explicitly rather than truncating silently.

## Verification

Synthetic PDF page and DOCX structural-block integration cases exercise exact span round trips,
idempotent reruns, wrong-version rejection, controlled unit conversion, project aliases, scoped
conflicts, persisted edit then approve, immutable review events, stale decisions, reviewer/viewer
roles, tenant isolation, and labelled JSON/CSV exports. A disposable database verifies upgrade,
downgrade to P08, and re-upgrade. Alembic reports no model drift. P08 live-provider tests remain
optional under its separate staging policy.

For local Docker on Windows, Redis publishes host port `16379` by default via `REDIS_HOST_PORT`;
containers continue to use `redis:6379`. Host Python defaults to `localhost:16379`.
