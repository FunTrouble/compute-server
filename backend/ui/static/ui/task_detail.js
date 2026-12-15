(function () {
  const page = document.getElementById("task-page");
  if (!page) return;
  const initial = JSON.parse(document.getElementById("initial-task").textContent);
  const terminalStatuses = new Set(page.dataset.terminalStatuses.split(","));
  let polling = true;
  let timer = null;
  let frames = [];
  let selectedFrameIndex = -1;
  let manualFrameSelection = false;
  let connectionLost = false;

  const statusLabels = {
    queued: "В очереди", running: "Выполняется", completed: "Завершена", failed: "Ошибка",
    cancelled: "Отменена", interrupted: "Прервана", timed_out: "Время истекло",
  };
  const taskTypeLabels = {
    square: "Квадрат числа", progress_test: "Тест с прогрессом", factorial: "Факториал",
    prime_check: "Проверка простоты", sierpinski: "Треугольник Серпинского",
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
    if (task.time_limit_seconds === null || task.time_limit_seconds === undefined) { section.hidden = true; return; }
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
    setText("task-type", taskTypeLabels[task.task_type] || task.task_type);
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

  function drawSierpinski(frame) {
    const canvas = document.getElementById("sierpinski-canvas");
    if (!canvas || !frame || !frame.data) return;
    const context = canvas.getContext("2d");
    const level = Number(frame.data.level || 0);
    const size = 2 ** level;
    const padding = 22;
    const triangleHeight = Math.sqrt(3) / 2;
    const scale = Math.min((canvas.width - padding * 2) / size, (canvas.height - padding * 2) / (size * triangleHeight));
    const side = size * scale;
    const height = side * triangleHeight;
    const originX = (canvas.width - side) / 2;
    const originY = (canvas.height - height) / 2;
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = "#2457a6";
    function triangle(x, y, currentSide, remaining) {
      if (remaining === 0) {
        context.beginPath();
        context.moveTo(x, y);
        context.lineTo(x + currentSide, y);
        context.lineTo(x + currentSide / 2, y + currentSide * triangleHeight);
        context.closePath();
        context.fill();
        return;
      }
      const half = currentSide / 2;
      triangle(x, y, half, remaining - 1);
      triangle(x + half, y, half, remaining - 1);
      triangle(x + half / 2, y + half * triangleHeight, half, remaining - 1);
    }
    triangle(originX, originY, side, level);
  }

  function renderSelectedFrame(index) {
    if (!frames.length) {
      selectedFrameIndex = -1;
      setText("frame-status", "Сохранённых кадров пока нет.");
      setText("frame-selection", "Кадр не выбран.");
      return;
    }
    selectedFrameIndex = Math.max(0, Math.min(index, frames.length - 1));
    const frame = frames[selectedFrameIndex];
    const slider = document.getElementById("frame-slider");
    if (slider) { slider.max = String(frames.length - 1); slider.value = String(selectedFrameIndex); }
    drawSierpinski(frame);
    setText("frame-status", `Сохранено кадров: ${frames.length}.`);
    setText("frame-selection", `Шаг ${frame.step} · ${dateText(frame.saved_at)}${manualFrameSelection ? " · ручной просмотр" : " · последнее состояние"}`);
  }

  async function refreshFrames() {
    if (!page.dataset.framesUrl) return;
    try {
      const response = await fetch(page.dataset.framesUrl, { credentials: "same-origin" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Не удалось получить историю кадров.");
      frames = data.frames || [];
      if (!frames.length) { renderSelectedFrame(-1); return; }
      if (!manualFrameSelection || selectedFrameIndex < 0) renderSelectedFrame(frames.length - 1);
      else renderSelectedFrame(Math.min(selectedFrameIndex, frames.length - 1));
    } catch (error) {
      setText("frame-status", `Ошибка истории кадров: ${error.message}`);
    }
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#039;"}[character]));
  }

  async function refresh(force) {
    if (!polling && !force) return;
    try {
      const [taskResponse, messagesResponse] = await Promise.all([fetch(page.dataset.detailUrl, { credentials: "same-origin" }), fetch(page.dataset.messagesUrl, { credentials: "same-origin" })]);
      if (taskResponse.status === 401 || messagesResponse.status === 401) { window.location.href = "/accounts/login/"; return; }
      const task = await taskResponse.json().catch(() => ({}));
      if (!taskResponse.ok) throw new Error(task.error || "Не удалось получить состояние задачи.");
      const messages = await messagesResponse.json().catch(() => ({}));
      if (!messagesResponse.ok) throw new Error(messages.error || "Не удалось получить историю сообщений.");
      updateTask(task);
      renderMessages(messages.messages || []);
      await refreshFrames();
      if (connectionLost) {
        document.getElementById("polling-note").textContent = "Соединение восстановлено. Состояние обновлено.";
        connectionLost = false;
      }
    } catch (error) {
      document.getElementById("polling-note").textContent = `Ошибка обновления: ${error.message}`;
      connectionLost = true;
    }
    if (polling) timer = window.setTimeout(refresh, 2000);
  }

  function stopPolling() {
    polling = false;
    if (timer) window.clearTimeout(timer);
    document.getElementById("polling-note").textContent = "Обновление остановлено: задача завершила работу.";
  }

  async function postAction(url, body, success) {
    const csrfInput = page.querySelector("[name=csrfmiddlewaretoken]");
    const box = document.getElementById("action-error");
    box.hidden = true;
    if (!csrfInput) { box.textContent = "Не удалось получить CSRF-токен."; box.hidden = false; return; }
    try {
      const response = await fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrfInput.value }, body: JSON.stringify(body || {}) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Операция не выполнена.");
      success(data);
    } catch (error) { box.textContent = error.message; box.hidden = false; }
  }

  document.getElementById("cancel-button")?.addEventListener("click", () => {
    if (window.confirm("Отменить ожидающую задачу?")) postAction(page.dataset.cancelUrl, {}, () => refresh());
  });
  document.getElementById("resume-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    const input = document.getElementById("id_time_limit_seconds");
    if (!input) {
      const box = document.getElementById("action-error");
      box.textContent = "Поле нового временного бюджета недоступно.";
      box.hidden = false;
      return;
    }
    const value = input.value.trim();
    postAction(page.dataset.resumeUrl, { time_limit_seconds: value === "" ? null : Number(value) }, (data) => { window.location.href = `/tasks/${data.id}/`; });
  });
  document.getElementById("frame-slider")?.addEventListener("input", (event) => {
    manualFrameSelection = true;
    renderSelectedFrame(Number(event.target.value));
  });
  document.getElementById("previous-frame")?.addEventListener("click", () => {
    manualFrameSelection = true;
    renderSelectedFrame(selectedFrameIndex - 1);
  });
  document.getElementById("next-frame")?.addEventListener("click", () => {
    manualFrameSelection = true;
    renderSelectedFrame(selectedFrameIndex + 1);
  });
  document.getElementById("latest-frame")?.addEventListener("click", () => {
    manualFrameSelection = false;
    renderSelectedFrame(frames.length - 1);
  });
  updateTask(initial);
  renderMessages([]);
  refreshFrames();
  refresh(true);
})();
