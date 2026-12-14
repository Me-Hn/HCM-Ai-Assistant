export interface ChatHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatQuestion {
  question: string;
  history?: ChatHistoryMessage[];
}

export interface ChatSource {
  policy_name: string;
  version: number;
  page_number: number | null;
  policy_id?: string;
  section?: string;
}

export interface ChatAnswer {
  answer: string;
  sources: ChatSource[];
  status?: string;
  export?: ChatExport;
}

export interface ChatExport {
  job_id: string;
  status: "queued" | "complete" | "failed";
  count: number;
  format: "table" | "csv" | "excel" | "pdf";
  download_url?: string;
  expires_at?: string;
  message?: string;
}

export interface CreditBalance {
  user_id: string;
  company_id: string;
  balance: number;
}
export interface CompanyPool {
  id: string;
  name: string;
  credit_pool: number;
}
export interface CompanyEmployee {
  id: string;
  name: string;
  role: string;
  credit_balance: number;
}
export interface CreditLedgerEntry {
  id: string;
  time: string;
  type: string;
  company_id: string;
  user_id: string;
  amount: number;
  balance_after: number;
}
export interface AssignCreditsRequest {
  employee_id: string;
  amount: number;
}
export interface GiveCompanyCreditsRequest {
  amount: number;
}
export interface RegisterCompanyRequest {
  name: string;
}
export interface RegisterEmployeeRequest {
  name: string;
}

export interface Policy {
  id: string;
  name: string;
  version: number;
  status: string;
  uploaded_by: string;
  created_at: string;
}
export interface PolicyUploadRequest {
  name: string;
  file: File;
}
export interface Identity {
  user_id: string;
  company_id: string;
  role: "employee" | "credit_manager" | "product_owner";
}

export interface DevelopmentCompany {
  id: string;
  name: string;
}

export interface DevelopmentEmployee {
  id: string;
  name: string;
  company_id: string;
}
