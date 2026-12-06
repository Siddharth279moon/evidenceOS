"""Permit review-event removal only inside an authorized project deletion.

Revision ID: a8d1c62f39e4
Revises: b3e95dc4a102
"""

from __future__ import annotations

from alembic import op

revision = "a8d1c62f39e4"
down_revision = "b3e95dc4a102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_review_event_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND (
                (
                    OLD.project_id::text = current_setting('evidenceos.deleting_project_id', true)
                    AND EXISTS (
                        SELECT 1 FROM deletion_tasks AS task
                        JOIN organization_memberships AS membership
                          ON membership.organization_id = task.organization_id
                         AND membership.user_id = task.actor_user_id
                        WHERE task.target_kind = 'project'
                          AND task.target_id = OLD.project_id
                          AND task.project_id = OLD.project_id
                          AND task.organization_id = OLD.organization_id
                          AND task.status = 'pending'
                          AND membership.role = 'owner'
                    )
                ) OR (
                    EXISTS (
                        SELECT 1 FROM deletion_tasks AS task
                        JOIN project_memberships AS membership
                          ON membership.project_id = task.project_id
                         AND membership.organization_id = task.organization_id
                         AND membership.user_id = task.actor_user_id
                        JOIN requirements AS requirement
                          ON requirement.id = OLD.requirement_id
                         AND requirement.project_id = OLD.project_id
                         AND requirement.organization_id = OLD.organization_id
                        WHERE task.target_kind = 'document_version'
                          AND task.target_id::text = current_setting(
                              'evidenceos.deleting_version_id', true
                          )
                          AND task.target_id = requirement.document_version_id
                          AND task.project_id = OLD.project_id
                          AND task.organization_id = OLD.organization_id
                          AND task.status = 'pending'
                          AND membership.role = 'editor'
                    )
                )
            )
            THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'review events are append-only';
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_review_event_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'review events are append-only';
        END $$;
        """
    )
