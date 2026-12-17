(function () {
    const cfg = window.ASK_MY_NOTES_CONFIG;
    const dropZone = document.getElementById("dropZone");
    const fileInput = document.getElementById("fileInput");
    const uploadStatus = document.getElementById("uploadStatus");
    const documentList = document.getElementById("documentList");
    const docScopeSelect = document.getElementById("docScopeSelect");
    const docCountEl = document.getElementById("docCount");
    const chatMessages = document.getElementById("chatMessages");
    const chatForm = document.getElementById("chatForm");
    const questionInput = document.getElementById("questionInput");
    const sendBtn = document.getElementById("sendBtn");
    const clearChatBtn = document.getElementById("clearChatBtn");

    function getCsrfToken() {
        const input = document.querySelector("input[name='csrfmiddlewaretoken']");
        return input ? input.value : "";
    }

    function escapeHtml(str) {
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function showUploadBanner(message, type) {
        uploadStatus.textContent = message;
        uploadStatus.className = `status-banner ${type}`;
    }

    function updateDocCount() {
        const count = documentList.querySelectorAll(".doc-item").length;
        docCountEl.textContent = count;
        const existingEmpty = document.getElementById("emptyDocsNotice");
        if (count === 0 && !existingEmpty) {
            const li = document.createElement("li");
            li.id = "emptyDocsNotice";
            li.className = "empty-docs";
            li.textContent = "No notes uploaded yet. Add a file above to build your private knowledge base.";
            documentList.appendChild(li);
        } else if (count > 0 && existingEmpty) {
            existingEmpty.remove();
        }
    }

    function appendDocumentToUI(doc) {
        const emptyNotice = document.getElementById("emptyDocsNotice");
        if (emptyNotice) {
            emptyNotice.remove();
        }

        const li = document.createElement("li");
        li.className = "doc-item";
        li.dataset.docId = doc.id;
        li.innerHTML = `
            <div class="doc-meta">
                <span class="doc-title" title="${escapeHtml(doc.title)}">${escapeHtml(doc.title)}</span>
                <span class="doc-sub">${escapeHtml(doc.file_type)} &middot; ${doc.word_count} words &middot; ${doc.chunk_count} chunks</span>
            </div>
            <button type="button" class="btn-icon delete-doc-btn" data-doc-id="${doc.id}" title="Delete document" aria-label="Delete ${escapeHtml(doc.title)}">&times;</button>
        `;
        documentList.prepend(li);

        const option = document.createElement("option");
        option.value = String(doc.id);
        option.textContent = doc.title;
        docScopeSelect.appendChild(option);

        updateDocCount();
    }

    async function handleFileUpload(file) {
        if (!file) return;
        showUploadBanner(`Processing "${file.name}"...`, "info");

        const formData = new FormData();
        formData.append("file", file);

        try {
            const response = await fetch(cfg.uploadUrl, {
                method: "POST",
                headers: { "X-CSRFToken": getCsrfToken() },
                body: formData
            });
            const data = await response.json();
            if (!response.ok || !data.ok) {
                showUploadBanner(data.error || "Upload failed.", "error");
                return;
            }
            appendDocumentToUI(data.document);
            showUploadBanner(
                `Added "${data.document.title}" (${data.document.chunk_count} chunks indexed).`,
                "success"
            );
        } catch (err) {
            showUploadBanner("Network error while uploading the document.", "error");
        } finally {
            fileInput.value = "";
        }
    }

    async function handleDeleteDocument(docId) {
        const url = cfg.deleteUrlTemplate.replace("/0/", `/${docId}/`);
        try {
            const response = await fetch(url, {
                method: "POST",
                headers: { "X-CSRFToken": getCsrfToken() }
            });
            const data = await response.json();
            if (response.ok && data.ok) {
                const item = documentList.querySelector(`.doc-item[data-doc-id="${docId}"]`);
                if (item) item.remove();
                const option = docScopeSelect.querySelector(`option[value="${docId}"]`);
                if (option) option.remove();
                updateDocCount();
            }
        } catch (err) {
            showUploadBanner("Could not delete document.", "error");
        }
    }

    function statusLabelFor(status) {
        switch (status) {
            case "empty_retrieval": return "No Matching Chunks";
            case "unanswerable": return "Not In Notes";
            case "no_documents": return "No Documents";
            case "llm_error": return "LLM Notice";
            default: return status;
        }
    }

    function renderMessage(msg) {
        const welcome = document.getElementById("welcomeState");
        if (welcome) welcome.remove();

        const article = document.createElement("article");
        article.className = `message message-${msg.role}`;

        const author = msg.role === "user" ? "You" : "Ask My Notes";
        const statusBadge =
            msg.role === "assistant" && msg.status !== "answered"
                ? `<span class="status-tag status-${escapeHtml(msg.status)}">${escapeHtml(statusLabelFor(msg.status))}</span>`
                : "";

        let sourcesHtml = "";
        if (msg.role === "assistant" && Array.isArray(msg.sources) && msg.sources.length > 0) {
            const items = msg.sources
                .map(
                    (src) => `
                    <li class="source-card">
                        <div class="source-head">
                            <strong>[Source ${src.source_number}] ${escapeHtml(src.document_title)}</strong>
                            <span>${escapeHtml(src.section_label)} &middot; Score ${src.score}</span>
                        </div>
                        <p class="source-excerpt">${escapeHtml(src.excerpt)}</p>
                    </li>`
                )
                .join("");
            sourcesHtml = `
                <details class="sources-drawer">
                    <summary>Retrieved Sources (${msg.sources.length} chunks)</summary>
                    <ul class="sources-list">${items}</ul>
                </details>`;
        }

        const bodyHtml = escapeHtml(msg.content).replace(/\n/g, "<br>");
        article.innerHTML = `
            <div class="message-meta">
                <span class="message-author">${author}</span>
                ${statusBadge}
                <span class="message-time">${escapeHtml(msg.created_at || "")}</span>
            </div>
            <div class="message-body">${bodyHtml}</div>
            ${sourcesHtml}
        `;

        chatMessages.appendChild(article);
        chatMessages.scrollTop = chatMessages.scrollHeight;
        return article;
    }

    async function submitQuestion(questionText) {
        const trimmed = questionText.trim();
        if (!trimmed) return;

        sendBtn.disabled = true;
        sendBtn.textContent = "Thinking...";
        questionInput.value = "";

        const pendingEl = renderMessage({
            role: "user",
            content: trimmed,
            status: "asked",
            created_at: "Now"
        });

        const thinkingEl = renderMessage({
            role: "assistant",
            content: "Searching relevant chunks and generating grounded answer...",
            status: "answered",
            sources: [],
            created_at: "..."
        });

        try {
            const response = await fetch(cfg.askUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },
                body: JSON.stringify({
                    question: trimmed,
                    document_id: docScopeSelect.value
                })
            });
            const data = await response.json();
            pendingEl.remove();
            thinkingEl.remove();

            if (!response.ok || !data.ok) {
                renderMessage({
                    role: "assistant",
                    content: data.error || "Could not process your question.",
                    status: "llm_error",
                    sources: [],
                    created_at: "Now"
                });
                return;
            }

            renderMessage(data.user_message);
            renderMessage(data.assistant_message);
        } catch (err) {
            thinkingEl.remove();
            renderMessage({
                role: "assistant",
                content: "Network error while contacting the server.",
                status: "llm_error",
                sources: [],
                created_at: "Now"
            });
        } finally {
            sendBtn.disabled = false;
            sendBtn.textContent = "Ask";
            questionInput.focus();
        }
    }

    dropZone.addEventListener("click", () => fileInput.click());
    dropZone.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            fileInput.click();
        }
    });
    dropZone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropZone.classList.add("drag-over");
    });
    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
    dropZone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropZone.classList.remove("drag-over");
        if (e.dataTransfer.files.length > 0) {
            handleFileUpload(e.dataTransfer.files[0]);
        }
    });

    fileInput.addEventListener("change", () => {
        if (fileInput.files.length > 0) {
            handleFileUpload(fileInput.files[0]);
        }
    });

    documentList.addEventListener("click", (e) => {
        const btn = e.target.closest(".delete-doc-btn");
        if (btn) {
            handleDeleteDocument(btn.dataset.docId);
        }
    });

    chatForm.addEventListener("submit", (e) => {
        e.preventDefault();
        submitQuestion(questionInput.value);
    });

    questionInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submitQuestion(questionInput.value);
        }
    });

    chatMessages.addEventListener("click", (e) => {
        const chip = e.target.closest(".chip");
        if (chip) {
            submitQuestion(chip.dataset.prompt || chip.textContent);
        }
    });

    clearChatBtn.addEventListener("click", async () => {
        const response = await fetch(cfg.clearUrl, {
            method: "POST",
            headers: { "X-CSRFToken": getCsrfToken() }
        });
        if (response.ok) {
            window.location.reload();
        }
    });

    chatMessages.scrollTop = chatMessages.scrollHeight;
})();
