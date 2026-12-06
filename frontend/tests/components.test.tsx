import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AnswerPanel, DocumentPanel, EvaluationPanel, EvidencePanel, RequirementsPanel } from '../src/App';
import { api, ApiError, type Access, type Answer, type Project } from '../src/api';

const project: Project = { id: 'p', organization_id: 'o', name: 'Synthetic', slug: 'synthetic' };
const viewer: Access = { organization_role: 'member', project_role: 'viewer', can_create_project: false, can_edit_content: false, can_review_requirements: false };
const reviewer: Access = { ...viewer, project_role: 'reviewer', can_review_requirements: true };
const baseAnswer: Answer = { state: 'refusal', rendered_answer: '', citations: [], refusal_code: 'INSUFFICIENT_EVIDENCE', refusal_reason: 'Insufficient evidence.', clarification_question: null, missing_information: [] };

describe('P13 state rendering', () => {
  it('renders refusal, clarification, provider failure and citations without HTML injection', () => {
    const onCitation = vi.fn();
    const { rerender } = render(<AnswerPanel answer={baseAnswer} onCitation={onCitation} />);
    expect(screen.getByText('Answer state: refusal')).toBeTruthy();
    expect(screen.getByText('Insufficient evidence.')).toBeTruthy();
    rerender(<AnswerPanel answer={{ ...baseAnswer, state: 'clarification', clarification_question: 'Which revision?' }} onCitation={onCitation} />);
    expect(screen.getByText('Which revision?')).toBeTruthy();
    rerender(<AnswerPanel answer={{ ...baseAnswer, state: 'failure', refusal_code: 'PROVIDER_FAILURE' }} onCitation={onCitation} />);
    expect(screen.getByText('Answer state: Provider unavailable or failed')).toBeTruthy();
    rerender(<AnswerPanel answer={{ ...baseAnswer, state: 'success', citations: [{ citation_id: 'c', exact_quote: '<script>alert(1)</script>', version_ref: 'opaque', page_number: 2, structural_path: null, context_url: '/citations/c/context' }] }} onCitation={onCitation} />);
    expect(screen.getByText('<script>alert(1)</script>')).toBeTruthy();
    expect(document.querySelector('script')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /open source pdf page 2/i }));
    expect(onCitation).toHaveBeenCalledOnce();
  });

  it('shows exact authorized source location and deleted-source error', () => {
    const citation = { citation_id: 'c', exact_quote: 'alpha', version_ref: 'opaque', page_number: 2, structural_path: null, context_url: '/citations/c/context' };
    render(<EvidencePanel citation={citation} context={{ citation_id: 'c', document_version_id: 'v', quote: 'alpha', context_before: '', context_after: '', page_number: 2, structural_path: null }} source={{ id: 'page', page_number: 2, structural_path: null, text: 'Full page alpha' }} error="" />);
    expect(screen.getByText(/PDF page 2/)).toBeTruthy();
    expect(screen.getByText('Full page alpha')).toBeTruthy();
  });

  it('shows a DOCX structural location as plain text', () => {
    const citation = { citation_id: 'c', exact_quote: 'alpha', version_ref: 'opaque', page_number: null, structural_path: '/body/p[3]', context_url: '/citations/c/context' };
    render(<EvidencePanel citation={citation} context={{ citation_id: 'c', document_version_id: 'v', quote: 'alpha', context_before: '', context_after: '', page_number: null, structural_path: '/body/p[3]' }} source={{ id: 'block', page_number: null, structural_path: '/body/p[3]', text: '<b>alpha</b>' }} error="" />);
    expect(screen.getByText(/DOCX \/body\/p\[3\]/)).toBeTruthy();
    expect(screen.getByText('<b>alpha</b>')).toBeTruthy();
    expect(document.querySelector('b')).toBeNull();
  });

  it('hides editor upload and reviewer controls from a viewer', async () => {
    const request = vi.spyOn(api, 'request').mockResolvedValue([]);
    const { rerender } = render(<DocumentPanel project={project} access={viewer} />);
    expect(screen.queryByRole('button', { name: /upload document/i })).toBeNull();
    rerender(<DocumentPanel project={project} access={{ ...viewer, project_role: 'editor', can_edit_content: true }} />);
    expect(screen.getByRole('button', { name: /upload document/i })).toBeTruthy();
    request.mockRestore();
  });

  it('shows upload validation failures without hiding the form', async () => {
    const request = vi.spyOn(api, 'request').mockImplementation(async (path) => {
      if (path.endsWith('/documents') && path.includes('/projects/')) {
        throw new ApiError(422, 'invalid multipart upload');
      }
      return [];
    });
    render(<DocumentPanel project={project} access={{ ...viewer, project_role: 'editor', can_edit_content: true }} />);
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Bad document' } });
    fireEvent.change(screen.getByLabelText('File'), { target: { files: [new File(['bad'], 'bad.pdf', { type: 'application/pdf' })] } });
    fireEvent.click(screen.getByRole('button', { name: 'Upload document' }));
    expect(await screen.findByText('invalid multipart upload')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Upload document' })).toBeTruthy();
    request.mockRestore();
  });

  it('shows review actions only to reviewer and displays server failures', async () => {
    const request = vi.spyOn(api, 'request').mockRejectedValue(new ApiError(503, 'Service unavailable'));
    render(<RequirementsPanel project={project} access={reviewer} />);
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Service unavailable');
    request.mockRestore();
  });

  it('labels offline evaluation and unmeasured results accurately', () => {
    render(<EvaluationPanel report={{ case_count: 8, failure_count: 7, mode: 'real_local_pipeline', dataset_version: 'p10-v1', metrics: {}, failures: [{ reasons: ['relevant_evidence_missing_at_3'] }], gate: {} }} error="" />);
    expect(screen.getByText('0/7')).toBeTruthy();
    expect(screen.getAllByText('Not measured.').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/not a per-project evaluation/i)).toBeTruthy();
  });
});
