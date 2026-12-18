import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Copy,
  RotateCcw,
  Sparkles,
  Square,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Button } from "../../components/Button";
import { apiRequest, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import type {
  ChatAnswer,
  ChatExport,
  ChatExportOffer,
  ChatQuestion,
  ChatSource,
} from "../../lib/types";
import { ExportAttachment } from "./ExportAttachment";
import { historyFor, readMessages, type Message } from "./chatState";
import "./chat.css";
import { CREDIT_BALANCE_CHANGED } from "../credits/CreditIndicator";

const examples = [
  "What is the probation period?",
  "How many annual leaves do I get?",
  "How is the late arrival charge calculated?",
  "Which policies can you answer questions about?",
];

function Composer({
  value,
  setValue,
  send,
  stop,
  loading,
  inputRef,
  copiedDraft,
  copyDraft,
}: {
  value: string;
  setValue: (value: string) => void;
  send: (question?: string) => void;
  stop: () => void;
  loading: boolean;
  inputRef: React.RefObject<HTMLTextAreaElement>;
  copiedDraft: boolean;
  copyDraft: () => void;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      if (!loading && value.trim()) send();
    }
  }
  function resize() {
    const input = inputRef.current;
    if (input) {
      input.style.height = "auto";
      input.style.height = `${Math.min(input.scrollHeight, 192)}px`;
    }
  }
  useEffect(resize, [value, inputRef]);
  return (
    <div className="chat-composer-wrap">
      <div className="chat-composer">
        <textarea
          ref={inputRef}
          aria-label="Ask a question"
          placeholder="Ask anything about company policies..."
          maxLength={2000}
          rows={2}
          value={value}
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className="composer-actions">
          {value.trim() && (
            <button
              type="button"
              className="composer-copy-button"
              aria-label="Copy draft"
              onClick={copyDraft}
            >
              {copiedDraft ? <Check size={16} /> : <Copy size={16} />}
              {copiedDraft ? "Copied" : "Copy"}
            </button>
          )}
          {loading ? (
            <button
              type="button"
              className="send-button"
              aria-label="Stop"
              title="Stop"
              onClick={stop}
            >
              <Square size={17} fill="currentColor" />
            </button>
          ) : (
            <button
              type="button"
              className="send-button"
              aria-label="Send"
              title="Send"
              disabled={!value.trim()}
              onClick={() => send()}
            >
              <ArrowUp size={20} />
            </button>
          )}
        </div>
      </div>
      <p className="chat-hint">
        The assistant can make mistakes. Check important details with HR.
      </p>
    </div>
  );
}

function SourceChips({ sources }: { sources?: ChatSource[] }) {
  if (!sources?.length) return null;
  return (
    <div className="source-chips" aria-label="Sources">
      {sources.map((source, index) => (
        <span
          key={`${source.policy_id || source.policy_name}-${source.version}-${source.page_number}-${index}`}
          className="source-chip"
          title={`${source.policy_name}, version ${source.version}${source.page_number ? `, page ${source.page_number}` : ""}`}
        >
          {source.policy_id ? `${source.policy_id} · ` : ""}
          {source.section || source.policy_name}
        </span>
      ))}
    </div>
  );
}

export function ChatPage() {
  const { auth } = useAuth();
  const storageKey = `hcm-chat-${auth?.role ?? "unknown"}-${auth?.companyId ?? "unknown"}-${auth?.employeeId ?? "none"}`;
  const [messages, setMessages] = useState<Message[]>(() =>
    readMessages(storageKey),
  );
  const [value, setValue] = useState("");
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const [offerBusy, setOfferBusy] = useState<string | null>(null);
  const [offerError, setOfferError] = useState<{ id: string; message: string } | null>(null);
  const [showLatest, setShowLatest] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);
  const nearBottomRef = useRef(true);

  const updateExport = useCallback(
    (messageId: string, status: Omit<ChatExport, "format">) => {
      setMessages((current) =>
        current.map((message) => {
          if (
            message.id !== messageId ||
            message.export?.job_id !== status.job_id
          )
            return message;
          const label = { pdf: "PDF report", docx: "Word document", excel: "Excel spreadsheet",
            csv: "CSV file", table: "table" }[message.export.format];
          const ready = { pdf: "🎉 Your PDF report is ready!", docx: "😊 Your Word document is ready!",
            excel: "🎊 Your Excel spreadsheet is ready!" } as const;
          return {
            ...message,
            content:
              status.status === "complete"
                ? ready[message.export.format as keyof typeof ready] || `Found ${status.count} rows. Your ${label} is ready.`
                : status.message || "The export failed. Please try again.",
            export: { ...message.export, ...status },
          };
        }),
      );
      if (status.status === "complete") window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    },
    [],
  );

  useEffect(() => {
    if (messages.length)
      sessionStorage.setItem(storageKey, JSON.stringify(messages));
    else sessionStorage.removeItem(storageKey);
  }, [messages, storageKey]);
  useEffect(() => {
    inputRef.current?.focus();
  }, []);
  useEffect(() => {
    if (nearBottomRef.current && listRef.current)
      listRef.current.scrollTop = listRef.current.scrollHeight;
    else if (messages.length) setShowLatest(true);
  }, [messages, loading]);

  async function send(question = value, retry = false) {
    const clean = question.trim();
    if (!clean || loading) return;
    const history = historyFor(messages, retry ? clean : undefined);
    if (!retry)
      setMessages((current) => [
        ...current,
        { id: crypto.randomUUID(), role: "user", content: clean },
      ]);
    else
      setMessages((current) =>
        current.filter(
          (message) =>
            !(message.role === "error" && message.question === clean),
        ),
      );
    setValue("");
    setLoading(true);
    nearBottomRef.current = true;
    const controller = new AbortController();
    abortRef.current = controller;
    const requestId = ++requestIdRef.current;
    try {
      const reply = await apiRequest<ChatAnswer>("/chat/ask", {
        method: "POST",
        body: (history.length
          ? { question: clean, history }
          : { question: clean }) satisfies ChatQuestion,
        signal: controller.signal,
        timeoutMs: 60_000,
      });
      if (requestId === requestIdRef.current)
        setMessages((current) => [
          ...current,
          {
            id: crypto.randomUUID(),
            role: "assistant",
            content: reply.answer,
            sources: reply.sources,
            export: reply.export,
            offer: reply.offer,
          },
        ]);
    } catch (error) {
      const message = controller.signal.aborted
        ? "Response stopped."
        : error instanceof ApiError
          ? error.message
          : "The search could not complete. Please try again.";
      if (requestId === requestIdRef.current)
        setMessages((current) => [
          ...current,
          {
            id: crypto.randomUUID(),
            role: "error",
            content: message,
            question: clean,
            status: error instanceof ApiError ? error.status : undefined,
          },
        ]);
    } finally {
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
      if (requestId === requestIdRef.current) {
        abortRef.current = null;
        setLoading(false);
        inputRef.current?.focus();
      }
    }
  }

  function newChat() {
    requestIdRef.current++;
    abortRef.current?.abort();
    abortRef.current = null;
    setLoading(false);
    setMessages([]);
    sessionStorage.removeItem(storageKey);
    setValue("");
    setOfferBusy(null);
    setOfferError(null);
    nearBottomRef.current = true;
    inputRef.current?.focus();
  }
  function scrollToLatest() {
    if (listRef.current)
      listRef.current.scrollTop = listRef.current.scrollHeight;
    nearBottomRef.current = true;
    setShowLatest(false);
  }
  function onScroll() {
    const list = listRef.current;
    if (!list) return;
    nearBottomRef.current =
      list.scrollHeight - list.scrollTop - list.clientHeight < 80;
    if (nearBottomRef.current) setShowLatest(false);
  }
  async function copy(id: string, content: string) {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(id);
      window.setTimeout(() => setCopied(null), 2000);
    } catch {
      setCopied(null);
    }
  }

  async function chooseExport(messageId: string, offer: ChatExportOffer, format: "pdf" | "docx" | "excel") {
    if (offerBusy) return;
    setOfferBusy(messageId);
    setOfferError(null);
    try {
      const started = await apiRequest<{ job_id?: string; status: string; count: number }>("/exports/jobs", {
        method: "POST",
        body: { dataset: offer.dataset, filters: offer.filters, format },
      });
      if (!started.job_id || !["queued", "complete"].includes(started.status)) {
        setOfferError({ id: messageId, message: started.status === "empty" ? "No matching records are available now." : "This file could not be prepared. Please try again." });
        return;
      }
      const name = { pdf: "PDF report", docx: "Word document", excel: "Excel spreadsheet" }[format];
      setMessages((current) => current.map((message) => message.id === messageId ? {
        ...message,
        content: `Preparing your ${name}…`,
        offer: undefined,
        export: { job_id: started.job_id!, status: started.status as "queued" | "complete", count: started.count, format },
      } : message));
    } catch (failure) {
      setOfferError({ id: messageId, message: failure instanceof ApiError ? failure.message : "The file could not be prepared. Please try again." });
    } finally {
      setOfferBusy(null);
    }
  }

  return (
    <div
      className={`chat-page ${messages.length ? "chat-active" : "chat-empty"}`}
    >
      <div className="chat-top">
        <span className="chat-top-title">Policy assistant</span>
        <Button
          variant="secondary"
          className="!min-h-9 !px-3 !text-sm"
          onClick={newChat}
        >
          New chat
        </Button>
      </div>
      {messages.length ? (
        <>
          <div
            className="chat-list"
            ref={listRef}
            onScroll={onScroll}
            aria-live="polite"
          >
            <div className="chat-list-inner">
              {messages.map((message) => (
                <div
                  key={message.id}
                  className={`chat-message ${message.role}`}
                >
                  {message.role === "user" ? (
                    <div className="user-message-content">
                      <div className="user-bubble">{message.content}</div>
                      <div className="message-tools user-message-tools">
                        <button
                          type="button"
                          aria-label="Copy message"
                          onClick={() => copy(message.id, message.content)}
                        >
                          {copied === message.id ? <Check size={15} /> : <Copy size={15} />}
                          {copied === message.id ? "Copied" : "Copy"}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="assistant-avatar">
                        <Sparkles size={17} />
                      </div>
                      <div className="assistant-content">
                        {message.role === "error" ? (
                          <div className="app-alert-error" role="alert">
                            <p>{message.content}</p>
                            <div className="mt-3 flex gap-3">
                              <Button
                                variant="secondary"
                                className="!min-h-9 !text-sm"
                                onClick={() =>
                                  send(message.question || "", true)
                                }
                              >
                                <RotateCcw size={15} /> Retry
                              </Button>
                              {(message.status === 401 ||
                                message.status === 403) && (
                                <a
                                  href="/"
                                  className="self-center text-sm text-accent underline"
                                >
                                  Switch role
                                </a>
                              )}
                            </div>
                          </div>
                        ) : (
                          <>
                            <div className="chat-markdown">
                              <ReactMarkdown
                                remarkPlugins={[remarkGfm]}
                                components={{
                                  table: ({ children }) => (
                                    <div className="markdown-table-wrap">
                                      <table>{children}</table>
                                    </div>
                                  ),
                                }}
                              >
                                {message.content}
                              </ReactMarkdown>
                            </div>
                            <SourceChips sources={message.sources} />
                            {message.offer && (
                              <div className="export-options" aria-label="File format options">
                                {([ ["pdf", "PDF"], ["docx", "Word document"], ["excel", "Excel spreadsheet"] ] as const).map(([format, label]) => (
                                  <Button key={format} variant="secondary" className="!min-h-9 !text-sm" disabled={offerBusy !== null} onClick={() => void chooseExport(message.id, message.offer!, format)}>
                                    {offerBusy === message.id ? "Preparing…" : label}
                                  </Button>
                                ))}
                                {offerError?.id === message.id && <p role="alert" className="w-full text-sm text-danger">{offerError.message}</p>}
                              </div>
                            )}
                            {message.export && (
                              <ExportAttachment
                                messageId={message.id}
                                exportInfo={message.export}
                                onStatus={updateExport}
                              />
                            )}
                            <div className="message-tools">
                              <button
                                type="button"
                                aria-label="Copy answer"
                                onClick={() =>
                                  copy(message.id, message.content)
                                }
                              >
                                {copied === message.id ? (
                                  <Check size={15} />
                                ) : (
                                  <Copy size={15} />
                                )}{" "}
                                {copied === message.id ? "Copied" : "Copy"}
                              </button>
                            </div>
                          </>
                        )}
                      </div>
                    </>
                  )}
                </div>
              ))}
              {loading && (
                <div className="chat-message assistant">
                  <div className="assistant-avatar">
                    <Sparkles size={17} />
                  </div>
                  <div
                    className="typing-dots"
                    role="status"
                    aria-label="Assistant is answering"
                  >
                    <span />
                    <span />
                    <span />
                  </div>
                </div>
              )}
            </div>
          </div>
          {showLatest && (
            <button className="scroll-latest" onClick={scrollToLatest}>
              <ArrowDown size={16} /> Scroll to latest
            </button>
          )}
          <Composer
            value={value}
            setValue={setValue}
            send={send}
            stop={() => abortRef.current?.abort()}
            loading={loading}
            inputRef={inputRef}
            copiedDraft={copied === "draft"}
            copyDraft={() => void copy("draft", value)}
          />
        </>
      ) : (
        <div className="chat-welcome">
          <div className="welcome-icon">
            <Sparkles size={25} />
          </div>
          <h1>How can I help with company policies today?</h1>
          <Composer
            value={value}
            setValue={setValue}
            send={send}
            stop={() => abortRef.current?.abort()}
            loading={loading}
            inputRef={inputRef}
            copiedDraft={copied === "draft"}
            copyDraft={() => void copy("draft", value)}
          />
          <div className="chat-examples">
            {examples.map((example) => (
              <button type="button" key={example} onClick={() => send(example)}>
                {example}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
