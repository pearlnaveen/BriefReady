export type Status = "confirmed" | "unclear" | "missing";
export type Priority = "high" | "medium" | "low";
export interface Requirement { id:string; category:string; statement:string; status:Status; evidence_quote?:string|null; explanation:string; client_question?:string|null }
export interface AmbiguityFlag { term:string; evidence_quote:string; why_unclear:string; clarification_needed:string }
export interface UnresolvedDecision { decision:string; why_it_matters:string; suggested_question:string; priority:Priority }
export interface BriefDraft { project_title:string; objective:string; scope_summary:string; confirmed_scope:string[]; unresolved_fields:string[]; assumptions:string[] }
export interface ChecklistItem { id:string; item:string; detail:string; status:"ready"|"to_confirm"; source_requirement_id?:string|null }
export interface ClientQuestion { id:string; question:string; reason:string; priority:Priority }
export interface AcceptanceCriterion {
  id: string;
  criterion: string;
  basis: "explicit" | "suggested";
  source_requirement_id?: string | null;
  evidence_quote?: string | null;
  requires_confirmation: boolean;
}
export interface AnalysisResponse { original_request:string; requirements:Requirement[]; ambiguity_flags:AmbiguityFlag[]; unresolved_decisions:UnresolvedDecision[]; brief:BriefDraft; deliverables_checklist:ChecklistItem[]; client_questions:ClientQuestion[]; acceptance_criteria?:AcceptanceCriterion[]; analysis_note:string }
export interface ClarificationResponseItem {
  decision_id: string;
  question: string;
  answer: string;
  status: "pending" | "resolved";
  updated_at?: string | null;
}
export interface ExportPdfRequest {
  original_request: string;
  brief: BriefDraft;
  requirements: Requirement[];
  ambiguity_flags: AmbiguityFlag[];
  unresolved_decisions: UnresolvedDecision[];
  deliverables_checklist: ChecklistItem[];
  completed_checklist_ids: string[];
  client_questions: ClientQuestion[];
  acceptance_criteria?: AcceptanceCriterion[];
  clarification_responses?: ClarificationResponseItem[];
  analysis_note: string;
  edited: boolean;
}
