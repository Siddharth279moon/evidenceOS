export interface User { id: string; email: string; display_name: string }
export interface Organization { id: string; name: string; slug: string }
export interface Project { id: string; organization_id: string; name: string; slug: string }
export interface Access { organization_role: 'owner' | 'member'; project_role: 'editor' | 'reviewer' | 'viewer' | null; can_create_project: boolean; can_edit_content: boolean; can_review_requirements: boolean }
export interface Document { id: string; title: string; role: string }
export interface Version { id: string; document_id: string; version_number: number; filename: string; media_type: string; processing_status: string }
export interface Job { id: string; document_version_id: string; status: string; attempt_count: number; max_attempts: number; error_category: string | null; error_code: string | null }
export interface Intake { document: Document; version: Version; ingestion_job: Job }
export interface Report { parsed_pages: number; failed_pages: number; ocr_pages: number; warnings_json: string[]; terminal_error_code: string | null }
export interface IndexStatus { id: string; status: string; chunk_count: number; error_code: string | null }
export interface Citation { citation_id: string; exact_quote: string; version_ref: string; page_number: number | null; structural_path: string | null; context_url: string }
export interface CitationContext { citation_id: string; document_version_id: string; quote: string; context_before: string; context_after: string; page_number: number | null; structural_path: string | null }
export interface SourceText { id: string; page_number: number | null; structural_path: string | null; text: string }
export interface Answer { state: 'success' | 'refusal' | 'clarification' | 'failure'; rendered_answer: string; citations: Citation[]; refusal_code: string | null; refusal_reason: string | null; clarification_question: string | null; missing_information: string[] }
export interface Requirement { id: string; canonical_name: string; raw_text: string; raw_value: string | null; raw_unit: string | null; normalized_value: string | null; normalized_unit: string | null; effective_value: string | null; effective_unit: string | null; review_state: string; reconciliation_state: string; evidence_quote: string; document_version_id: string; page_id: string | null; extraction_block_id: string | null; structural_path: string | null; page_number: number | null; last_event_id: string | null }
export interface ReviewEvent { id: string; actor_user_id: string; action: string; reason: string | null; before_state: object | null; after_state: object; created_at: string }

export class ApiError extends Error { constructor(public status: number, message: string) { super(message); } }

export class Api {
  private token: string | null = null;
  private expiresAt = 0;
  private expiryTimer: ReturnType<typeof setTimeout> | null = null;
  onExpired?: () => void;

  async login(email: string, password: string): Promise<User> {
    const form = new URLSearchParams({ username: email, password });
    const issued = await this.request<{access_token: string; expires_in: number}>('/auth/token', { method: 'POST', body: form });
    this.token = issued.access_token;
    this.expiresAt = Date.now() + issued.expires_in * 1000;
    this.expiryTimer = setTimeout(() => { this.clear(); this.onExpired?.(); }, issued.expires_in * 1000);
    try { return await this.request<User>('/auth/me'); }
    catch (error) { this.clear(); throw error; }
  }

  clear() { this.token = null; this.expiresAt = 0; if (this.expiryTimer) clearTimeout(this.expiryTimer); this.expiryTimer = null; }
  async logout() { try { if (this.token) await this.request('/auth/logout', { method: 'POST' }); } finally { this.clear(); } }

  async request<T>(path: string, options: RequestInit = {}): Promise<T> {
    if (this.token && Date.now() >= this.expiresAt) { this.clear(); this.onExpired?.(); throw new ApiError(401, 'Session expired. Sign in again.'); }
    const headers = new Headers(options.headers);
    if (this.token) headers.set('Authorization', `Bearer ${this.token}`);
    if (options.body && !(options.body instanceof FormData) && !(options.body instanceof URLSearchParams)) headers.set('Content-Type', 'application/json');
    const response = await fetch(path, { ...options, headers });
    if (response.status === 401 && this.token) { this.clear(); this.onExpired?.(); }
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      const detail = typeof payload.detail === 'string' ? payload.detail : `Request failed (${response.status}).`;
      throw new ApiError(response.status, detail);
    }
    if (response.status === 204) return undefined as T;
    return response.json() as Promise<T>;
  }

  json<T>(path: string, body: object, headers?: HeadersInit) { return this.request<T>(path, { method: 'POST', body: JSON.stringify(body), headers }); }
  async download(path: string): Promise<Blob> {
    if (!this.token || Date.now() >= this.expiresAt) { this.clear(); this.onExpired?.(); throw new ApiError(401, 'Session expired. Sign in again.'); }
    const response = await fetch(path, { headers: { Authorization: `Bearer ${this.token}` } });
    if (!response.ok) throw new ApiError(response.status, `Download failed (${response.status}).`);
    return response.blob();
  }
}

export const api = new Api();
