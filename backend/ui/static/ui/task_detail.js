(function () {
  const page = document.getElementById("task-page");
  if (!page) return;
  const initial = JSON.parse(document.getElementById("initial-task").textContent);
  const terminalStatuses = new Set(page.dataset.terminalStatuses.split(","));
  let polling = true;
  let timer = null;

  const statusLabels = {
    queued: "В очереди", running: "Выполняется", completed: "Завершена", failed: "Ошибка",
    cancelled: "Отменена", interrupted: "Прервана", timed_out: "Время истекло",
  };
  const pretty = (value) => value === null || value === undefined ? "Нет данных" : JSON.stringify(value, null, 2);
  const dateText = (value) => value ? new Date(value).toLocaleString("ru-RU") : "—";
  const durationText = (seconds) => {
    if (seconds === null || seconds === undefined) return "—";
    const whole = Math.max(0, Math.floor(seconds));
    const minutes = Math.floor(whole / 60);
    return `${minutes ? `${minutes} мин ` : ""}${whole % 60} с`;
  };

  function setText(id, value) { const element = document.getElementById(id); if (element) element.textContent = value; }

  function updateBudget(task) {
    const section = document.getElementById("budget-section");
    if (!task.time_limit_seconds) { section.hidden = true; return; }
    section.hidden = false;
    let elapsed = 0;
    if (task.started_at) {
      const end = task.finished_at ? new Date(task.finished_at) : new Date();
      elapsed = Math.max(0, (end - new Date(task.started_at)) / 1000);
    }
    const budget = task.time_limit_seconds;
    const share = Math.min(100, elapsed / budget * 100);
    setText("budget-value", `${Math.round(share)}%`);
    setText("elapsed-value", durationText(elapsed));
    setText("remaining-value", durationText(Math.max(0, budget - elapsed)));
    document.getElementById("budget-bar").style.width = `${share}%`;
  }

  function updateTask(task) {
    const status = document.getElementById("task-status");
    status.textContent = statusLabels[task.status] || task.status;
    status.className = `status status-${task.status}`;
    setText("task-type", task.task_type);
    setText("overtake-count", task.overtake_count);
    setText("parameters", pretty(task.parameters));
    setText("partial-result", pretty(task.partial_result));
    setText("result", pretty(task.result));
    setText("checkpoint", pretty(task.checkpoint));
    setText("checkpoint-time", task.checkpoint_updated_at ? `Последнее сохранение: ${dateText(task.checkpoint_updated_at)}` : "Checkpoint ещё не сохранён.");
    const error = document.getElementById("task-error");
    error.textContent = task.error || "";
    error.hidden = !task.error;
    const progressValue = document.getElementById("progress-value");
    const progressBar = document.getElementById("progress-bar");
    const note = document.getElementById("progress-note");
    if (task.progress === null || task.progress === undefined) {
      progressValue.textContent = "Не передана";
      progressBar.classList.add("indeterminate");
      progressBar.style.width = "100%";
      note.textContent = task.status === "queued" ? "Задача ожидает свободного worker." : "Вычислитель не передал процент выполнения.";
    } else {
      progressValue.textContent = `${task.progress}%`;
      progressBar.classList.remove("indeterminate");
      progressBar.style.width = `${task.progress}%`;
      note.textContent = "Процент отражает степень завершённости алгоритма, а не расход времени.";
    }
    document.getElementById("cancel-block").hidden = task.status !== "queued";
    const resumeBlock = document.getElementById("resume-block");
    resumeBlock.hidden = !task.can_resume || !terminalStatuses.has(task.status);
    updateBudget(task);
    if (terminalStatuses.has(task.status)) stopPolling();
  }

  function renderMessages(items) {
    const container = document.getElementById("messages");
    if (!items.length) { container.innerHTML = '<p class="muted">Сообщений пока нет.</p>'; return; }
    container.innerHTML = items.map((message) => `<article class="message"><div>${escapeHtml(message.text)}</div><div class="message-meta">${dateText(message.created_at)}${message.progress === null ? "" : ` · ${message.progress}%`}</div></article>`).join("");
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#039;"}[character]));
  }

  async function refresh(force) {
    if (!polling && !force) return;
    try {
      const [taskResponse, messagesResponse] = await Promise.all([fetch(page.dataset.detailUrl, { credentials: "same-origin" }), fetch(page.dataset.messagesUrl, { credentials: "same-origin" })]);
      if (taskResponse.status === 401) { window.location.href = "/accounts/login/"; return; }
      const task = await taskResponse.json();
      const messages = await messagesResponse.json();
      if (!taskResponse.ok) throw new Error(task.error || "Не удалось получить состояние задачи.");
      updateTask(task);
      renderMessages(messages.messages || []);
    } catch (error) {
      document.getElementById("polling-note").textContent = `Ошибка обновления: ${error.message}`;
    }
    if (polling) timer = window.setTimeout(refresh, 2000);
  }

  function stopPolling() {
    polling = false;
    if (timer) window.clearTimeout(timer);
    document.getElementById("polling-note").textContent = "Обновление остановлено: задача завершила работу.";
  }

  async function postAction(url, body, success) {
    const csrf = page.querySelector("[name=csrfmiddlewaretoken]").value;
    const box = document.getElementById("action-error");
    box.hidden = true;
    try {
      const response = await fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf }, body: JSON.stringify(body || {}) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Операция не выполнена.");
      success(data);
    } catch (error) { box.textContent = error.message; box.hidden = false; }
  }

  document.getElementById("cancel-button")?.addEventListener("click", () => postAction(page.dataset.cancelUrl, {}, () => refresh()));
  document.getElementById("resume-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = document.getElementById("id_time_limit_seconds").value.trim();
    postAction(page.dataset.resumeUrl, { time_limit_seconds: value === "" ? null : Number(value) }, (data) => { window.location.href = `/tasks/${data.id}/`; });
  });
  updateTask(initial);
  renderMessages([]);
  refresh(true);
})();
