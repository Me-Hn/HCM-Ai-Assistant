(() => {
  const form = document.getElementById("chat-form");
  const messages = document.getElementById("chat-messages");
  const questionInput = document.getElementById("chat-question");
  if (!form || !messages || !questionInput) return;
  const history = Array.from(messages.querySelectorAll(".chat-turn")).map((box) => ({
    role: box.classList.contains("user-turn") ? "user" : "assistant",
    content: box.querySelector("p")?.textContent || "",
  }));
  if (history.length && history[history.length - 1].role === "user") history.pop();

  form.querySelectorAll("[data-example]").forEach((chip) => {
    chip.addEventListener("click", () => {
      questionInput.value = chip.dataset.example;
      questionInput.focus();
    });
  });

  function turn(label, text, className, source) {
    const box = document.createElement("div");
    box.className = `chat-turn ${className}`;
    const title = document.createElement("strong");
    title.textContent = label;
    const body = document.createElement("p");
    body.textContent = text;
    box.append(title, body);
    if (source) {
      const citation = document.createElement("p");
      citation.className = "chat-source";
      citation.textContent = source;
      box.append(citation);
    }
    messages.append(box);
    box.scrollIntoView({ block: "nearest" });
    return box;
  }

  async function pollExport(box) {
    const jobId = box.dataset.exportJob;
    if (!jobId || box.querySelector("a")) return;
    const path = `/exports/jobs/${jobId}`;
    for (let attempt = 0; attempt < 180 && box.isConnected; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 5000));
      try {
        const response = await fetch(path, { credentials: "same-origin" });
        if (!response.ok) throw new Error("status failed");
        const status = await response.json();
        if (status.status === "failed") {
          box.querySelector("p").textContent = status.message || "The export failed. Please try again.";
          return;
        }
        if (status.status === "complete") {
          const link = document.createElement("a");
          link.href = status.download_url;
          link.textContent = box.dataset.exportFormat === "table" ? "View table" : `Download ${box.dataset.exportFormat.toUpperCase()}`;
          const line = document.createElement("p");
          line.append(link);
          box.append(line);
          box.querySelector("p").textContent = `Found ${status.count} rows. Your export is ready.`;
          return;
        }
      } catch (_) {
        box.querySelector("p").textContent = "Could not check the export status. Please try again.";
        return;
      }
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = questionInput.value.trim();
    if (!question || question.length > 2000) return;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    const payload = new FormData(form);
    payload.set("question", question);
    payload.set("history", JSON.stringify(history.slice(-4).map((message) => ({
      role: message.role,
      content: message.content.slice(0, 500),
    }))));
    turn("You", question, "user-turn");
    questionInput.value = "";
    const pending = turn("Assistant", "Working on your request…", "assistant-turn");
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: payload,
        credentials: "same-origin",
        headers: { Accept: "text/html" },
      });
      if (response.redirected && new URL(response.url).pathname === "/login") {
        window.location.assign(response.url);
        return;
      }
      const html = new DOMParser().parseFromString(await response.text(), "text/html");
      const reply = html.querySelector("#chat-messages .assistant-turn");
      const error = html.querySelector(".alert.error");
      if (reply) {
        pending.replaceWith(reply);
        pollExport(reply);
        history.push({ role: "user", content: question });
        history.push({ role: "assistant", content: reply.querySelector("p")?.textContent || "" });
        if (history.length > 4) history.splice(0, history.length - 4);
      } else {
        pending.querySelector("p").textContent = error?.textContent || "The search could not complete. Please try again.";
      }
    } catch (_) {
      pending.querySelector("p").textContent = "The search could not complete. Please try again.";
    } finally {
      button.disabled = false;
      questionInput.focus();
    }
  });
})();
