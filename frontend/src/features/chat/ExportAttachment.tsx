import { useEffect, useState } from "react";
import { Download, RotateCcw } from "lucide-react";
import { Button } from "../../components/Button";
import { apiRequest, ApiError, type DownloadedFile } from "../../lib/api";
import type { ChatExport } from "../../lib/types";

type ExportStatus = Omit<ChatExport, "format">;

const formatNames: Record<ChatExport["format"], string> = {
  table: "table",
  csv: "CSV",
  excel: "Excel",
  pdf: "PDF",
  docx: "Word document",
};

export function ExportAttachment({
  messageId,
  exportInfo,
  onStatus,
}: {
  messageId: string;
  exportInfo: ChatExport;
  onStatus: (messageId: string, status: ExportStatus) => void;
}) {
  const [pollError, setPollError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (exportInfo.status !== "queued") return;
    let active = true;
    let timer: number | undefined;
    const path = `/exports/jobs/${encodeURIComponent(exportInfo.job_id)}`;

    async function poll() {
      try {
        const status = await apiRequest<ExportStatus>(path);
        if (!active) return;
        setPollError(null);
        if (status.status === "complete" || status.status === "failed") {
          onStatus(messageId, status);
        } else {
          timer = window.setTimeout(() => void poll(), 2000);
        }
      } catch (error) {
        if (!active) return;
        if (error instanceof ApiError && error.status === 404) {
          onStatus(messageId, {
            job_id: exportInfo.job_id,
            count: exportInfo.count,
            status: "failed",
            message: "Export is no longer available. Please request it again.",
          });
        } else {
          setPollError(
            error instanceof ApiError
              ? error.message
              : "Could not check the export. Please try again.",
          );
        }
      }
    }

    void poll();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [
    messageId,
    exportInfo.job_id,
    exportInfo.status,
    exportInfo.count,
    onStatus,
    retry,
  ]);

  async function download() {
    setDownloading(true);
    setDownloadError(null);
    try {
      const file = await apiRequest<DownloadedFile>(
        `/exports/jobs/${encodeURIComponent(exportInfo.job_id)}/content`,
        { responseType: "file", timeoutMs: 60_000 },
      );
      const url = URL.createObjectURL(file.blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = file.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        onStatus(messageId, {
          job_id: exportInfo.job_id,
          count: exportInfo.count,
          status: "failed",
          message: "Export is no longer available. Please request it again.",
        });
      } else {
        setDownloadError(
          error instanceof ApiError
            ? error.message
            : "Could not download the export. Please try again.",
        );
      }
    } finally {
      setDownloading(false);
    }
  }

  if (exportInfo.status === "failed") return null;

  const name = formatNames[exportInfo.format];
  return (
    <div className="export-attachment">
      {exportInfo.status === "complete" ? (
        <Button
          variant="secondary"
          className="!min-h-9 !text-sm"
          disabled={downloading}
          onClick={() => void download()}
        >
          <Download size={16} />{" "}
          {downloading ? "Downloading…" : `Download ${name}`}
        </Button>
      ) : pollError ? (
        <div role="alert">
          <p>{pollError}</p>
          <Button
            variant="secondary"
            className="!min-h-9 !text-sm"
            onClick={() => {
              setPollError(null);
              setRetry((value) => value + 1);
            }}
          >
            <RotateCcw size={15} /> Check again
          </Button>
        </div>
      ) : (
        <p role="status">Preparing {name}…</p>
      )}
      {downloadError && <p role="alert">{downloadError}</p>}
    </div>
  );
}
