import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { apiRequest, ApiError } from "../../lib/api";

type Model = {
  id: number;
  level: "light" | "strong";
  provider: string;
  model_name: string;
  active: boolean;
};

type Company = { id: string; name: string };
type CompanySetting = { company_id: string; light_model_id: number | null };
type OwnerSettings = {
  models: Model[];
  companies: Company[];
  company_settings: CompanySetting[];
  provider_configured: Record<string, boolean>;
};

type Connection = { id: number; provider: string; display_name: string; key_suffix: string; status: string };
type Assignment = { tier: string; connection_id: number; model_name: string; fallback_max_complexity: string | null };
type RoutingPolicy = { strong_allowed: boolean; auto_fallback: boolean; strong_for_personal_data: boolean };
type Routing = { connections: Connection[]; assignments: Assignment[]; missing_tiers: string[]; policy: RoutingPolicy };
const TIERS = ["simple", "medium", "complex", "fallback"] as const;

function CompanyRoutingEditor({ companies }: { companies: Company[] }) {
  const [companyId, setCompanyId] = useState("");
  const [routing, setRouting] = useState<Routing | null>(null);
  const [provider, setProvider] = useState("groq");
  const [displayName, setDisplayName] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [editId, setEditId] = useState("");
  const [testModel, setTestModel] = useState("");
  const [drafts, setDrafts] = useState<Record<string, Assignment>>({});
  const [policy, setPolicy] = useState<RoutingPolicy>({ strong_allowed: false, auto_fallback: false, strong_for_personal_data: false });
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function load(id: string) {
    if (!id) { setRouting(null); return; }
    try {
      const result = await apiRequest<Routing>(`/owner/settings/companies/${encodeURIComponent(id)}/routing`);
      setRouting(result);
      setDrafts(Object.fromEntries(result.assignments.map((item) => [item.tier, item])));
      setPolicy(result.policy);
      setError("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Routing settings could not be loaded.");
    }
  }

  async function saveConnection() {
    if (!companyId) return;
    setError(""); setMessage("");
    try {
      await apiRequest(`/owner/settings/companies/${encodeURIComponent(companyId)}/connections${editId ? `/${editId}` : ""}`, {
        method: editId ? "PUT" : "POST",
        body: { provider, display_name: displayName, api_key: apiKey },
      });
      setApiKey(""); setDisplayName(""); setEditId("");
      setMessage("Provider connection saved.");
      await load(companyId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Connection could not be saved.");
      setApiKey("");
    }
  }

  async function testConnection(id: number) {
    setError(""); setMessage("");
    try {
      const result = await apiRequest<{ message: string; success: boolean }>(
        `/owner/settings/companies/${encodeURIComponent(companyId)}/connections/${id}/test`,
        { method: "POST", body: { model_name: testModel } },
      );
      setMessage(result.message);
      await load(companyId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Connection test failed.");
    }
  }

  async function saveAssignment(tier: typeof TIERS[number]) {
    const draft = drafts[tier];
    if (!draft) return;
    setError(""); setMessage("");
    try {
      await apiRequest(`/owner/settings/companies/${encodeURIComponent(companyId)}/routing/${tier}`, {
        method: "PUT",
        body: {
          connection_id: Number(draft.connection_id), model_name: draft.model_name,
          fallback_max_complexity: tier === "fallback" ? draft.fallback_max_complexity : null,
        },
      });
      setMessage(`${tier} assignment saved.`);
      await load(companyId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Assignment could not be saved.");
    }
  }

  async function savePolicy() {
    setError(""); setMessage("");
    try {
      await apiRequest(`/owner/settings/companies/${encodeURIComponent(companyId)}`, {
        method: "PUT", body: policy,
      });
      setMessage("Routing permissions saved.");
      await load(companyId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Routing permissions could not be saved.");
    }
  }

  function updateDraft(tier: string, patch: Partial<Assignment>) {
    const current = drafts[tier] ?? { tier, connection_id: 0, model_name: "", fallback_max_complexity: null };
    setDrafts({ ...drafts, [tier]: { ...current, ...patch } });
  }

  return <Card className="mb-6">
    <h2 className="mb-2 text-lg font-semibold">Company routing</h2>
    <p className="mb-4 text-sm text-ink-muted">Configure provider connections once, then assign models to each request tier.</p>
    <label className="app-label" htmlFor="routing-company">Company</label>
    <select id="routing-company" className="app-field mb-4" value={companyId}
      onChange={(event) => { setCompanyId(event.target.value); setMessage(""); void load(event.target.value); }}>
      <option value="">Select a company</option>
      {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
    </select>
    {error && <p role="alert" className="mb-3 text-red-700">{error}</p>}
    {message && <p role="status" className="mb-3">{message}</p>}
    {companyId && routing && <>
      {routing.missing_tiers.length > 0 && <p className="mb-3" role="status">Not configured: {routing.missing_tiers.join(", ")}</p>}
      <h3 className="mb-2 font-semibold">Provider connections</h3>
      <div className="space-y-2 mb-4">
        {routing.connections.map((connection) => <div key={connection.id} className="flex flex-wrap items-center gap-2">
          <span>{connection.display_name} · {connection.provider} · key ending {connection.key_suffix} · {connection.status}</span>
          <Button type="button" onClick={() => {
            setEditId(String(connection.id)); setProvider(connection.provider);
            setDisplayName(connection.display_name); setApiKey("");
          }}>Update key</Button>
          <Button type="button" onClick={() => void testConnection(connection.id)}>Test Connection</Button>
        </div>)}
      </div>
      <label className="app-label" htmlFor="test-model">Model ID for connection test</label>
      <input id="test-model" className="app-field mb-4" value={testModel} onChange={(event) => setTestModel(event.target.value)} placeholder="Provider model ID" />
      <div className="grid gap-2 md:grid-cols-3 mb-3">
        <label className="app-label">Provider
          <select className="app-field" value={provider} disabled={Boolean(editId)} onChange={(event) => setProvider(event.target.value)}>
            <option value="groq">Groq</option><option value="gemini">Gemini</option>
            <option value="qwen">Qwen</option><option value="openai_compatible">OpenAI compatible</option>
          </select>
        </label>
        <label className="app-label">Display name
          <input className="app-field" value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        </label>
        <label className="app-label">API key
          <input className="app-field" type="password" autoComplete="new-password" value={apiKey}
            onChange={(event) => setApiKey(event.target.value)} />
        </label>
      </div>
      <Button type="button" onClick={() => void saveConnection()}>{editId ? "Save updated key" : "Add connection"}</Button>
      {editId && <Button type="button" onClick={() => { setEditId(""); setDisplayName(""); setApiKey(""); }}>Cancel</Button>}
      <h3 className="mt-6 mb-2 font-semibold">Model assignments</h3>
      <div className="space-y-4">
        {TIERS.map((tier) => <div key={tier} className="grid gap-2 md:grid-cols-4 items-end">
          <strong className="capitalize">{tier}</strong>
          <label className="app-label">Connection
            <select className="app-field" value={drafts[tier]?.connection_id ?? ""}
              onChange={(event) => updateDraft(tier, { connection_id: Number(event.target.value) })}>
              <option value="">Not configured</option>
              {routing.connections.map((connection) => <option key={connection.id} value={connection.id}>
                {connection.display_name} ({connection.provider})
              </option>)}
            </select>
          </label>
          <label className="app-label">Model ID
            <input className="app-field" value={drafts[tier]?.model_name ?? ""}
              onChange={(event) => updateDraft(tier, { model_name: event.target.value })} />
          </label>
          {tier === "fallback" && <label className="app-label">Maximum complexity
            <select className="app-field" value={drafts[tier]?.fallback_max_complexity ?? ""}
              onChange={(event) => updateDraft(tier, { fallback_max_complexity: event.target.value || null })}>
              <option value="">Select capability</option><option value="simple">Simple</option>
              <option value="medium">Medium</option><option value="complex">Complex</option>
            </select>
          </label>}
          <Button type="button" onClick={() => void saveAssignment(tier)}>Save {tier}</Button>
        </div>)}
      </div>
      <h3 className="mt-6 mb-2 font-semibold">Routing permissions</h3>
      <div className="flex flex-wrap gap-4 mb-3">
        {([
          ["strong_allowed", "Allow complex models"],
          ["auto_fallback", "Allow automatic fallback"],
          ["strong_for_personal_data", "Allow personal data on complex models"],
        ] as const).map(([key, label]) => <label key={key}>
          <input type="checkbox" checked={policy[key]}
            onChange={(event) => setPolicy({ ...policy, [key]: event.target.checked })} /> {label}
        </label>)}
      </div>
      <Button type="button" onClick={() => void savePolicy()}>Save routing permissions</Button>
    </>}
  </Card>;
}

function modelLabel(model: Model | undefined): string {
  return model ? `${model.provider} · ${model.model_name}` : "No default model configured";
}

export function CompanyModelsPage() {
  const [data, setData] = useState<OwnerSettings | null>(null);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(async (): Promise<boolean> => {
    setLoading(true);
    setError(null);
    try {
      const result = await apiRequest<OwnerSettings>("/owner/settings");
      setData(result);
      setChoices(Object.fromEntries(result.companies.map((company) => [
        company.id,
        String(result.company_settings.find((setting) => setting.company_id === company.id)?.light_model_id ?? ""),
      ])));
      return true;
    } catch (failure) {
      setData(null);
      setError(failure instanceof ApiError ? failure : new ApiError(0, "Model settings could not be loaded."));
      return false;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  async function save(companyId: string) {
    setSaving(companyId);
    setError(null);
    setNotice(null);
    try {
      await apiRequest(`/owner/settings/companies/${encodeURIComponent(companyId)}/light-model`, {
        method: "PUT",
        body: { light_model_id: choices[companyId] ? Number(choices[companyId]) : null },
      });
      if (await reload()) {
        setNotice(`Model selection saved for ${data?.companies.find((company) => company.id === companyId)?.name ?? companyId}.`);
      }
    } catch (failure) {
      setError(failure instanceof ApiError ? failure : new ApiError(0, "The model selection could not be saved."));
    } finally {
      setSaving(null);
    }
  }

  const lightModels = data?.models.filter((model) => model.level === "light") ?? [];
  const globalLight = lightModels.find((model) => model.active);
  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Product owner</p>
      <h1 className="page-heading">Model settings</h1>
      <p className="mb-6 text-ink-muted">Choose the model used for each company’s policy answers. A company set to “Global default” follows the active Light model. Optional Gemini policy reranking is a separate call.</p>
      {notice && <div className="app-alert-success mb-5" role="status">{notice}</div>}
      {error && <ErrorNotice error={error} retry={() => void reload()} />}
      {loading && !data && <Spinner label="Loading model settings…" />}
      {data && <>
        <CompanyRoutingEditor companies={data.companies} />
        <Card className="mb-6">
          <h2 className="mb-2 text-lg font-semibold">Global default</h2>
          <p>{modelLabel(globalLight)}</p>
        </Card>
        <div className="space-y-4">
          {data.companies.length ? data.companies.map((company) => {
            const selected = choices[company.id] ?? "";
            const savedId = data.company_settings.find((setting) => setting.company_id === company.id)?.light_model_id;
            const current = savedId === null || savedId === undefined
              ? globalLight : lightModels.find((model) => model.id === savedId);
            return <Card key={company.id}>
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div className="min-w-48 flex-1">
                  <h2 className="text-lg font-semibold">{company.name}</h2>
                  <p className="text-sm text-ink-muted">{company.id}</p>
                  <p className="mt-2 text-sm">Current selection: <strong>{modelLabel(current)}</strong></p>
                </div>
                <div className="min-w-60 flex-1">
                  <label className="app-label" htmlFor={`model-${company.id}`}>Policy answer model for {company.name}</label>
                  <select
                    id={`model-${company.id}`}
                    className="app-field"
                    value={selected}
                    onChange={(event) => setChoices({ ...choices, [company.id]: event.target.value })}
                  >
                    <option value="">Global default ({modelLabel(globalLight)})</option>
                    {lightModels.map((model) => <option key={model.id} value={model.id}>
                      {modelLabel(model)}{data.provider_configured?.[model.provider] === false ? " · server key missing" : ""}
                    </option>)}
                  </select>
                </div>
                <Button type="button" disabled={saving !== null || loading} onClick={() => void save(company.id)}>Save model</Button>
              </div>
            </Card>;
          }) : <Card><EmptyState>No companies are available.</EmptyState></Card>}
        </div>
      </>}
    </div>
  );
}
