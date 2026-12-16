(function () {
  const page = document.getElementById("task-page");
  if (!page) return;

  const initial = JSON.parse(document.getElementById("initial-task").textContent);
  const terminalStatuses = new Set(page.dataset.terminalStatuses.split(","));
  const resumableStatuses = new Set(["failed", "interrupted", "timed_out"]);
  let currentTask = initial;
  let polling = true;
  let timer = null;
  let frames = [];
  let selectedFrameIndex = -1;
  let manualFrameSelection = false;
  let connectionLost = false;
  window.AppLoading?.show("Загрузка состояния…");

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

  function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value;
  }

  function progressState(status) {
    if (status === "running" || status === "queued") return "выполняется";
    if (status === "failed") return "завершено с ошибкой";
    if (status === "interrupted") return "прервано";
    if (status === "timed_out") return "время истекло";
    if (status === "cancelled") return "отменено";
    return "завершено";
  }

  function formatSquare(value) {
    if (!value) return "Результат появится после завершения.";
    return `${value.value}² = ${value.square}`;
  }

  function formatFactorial(value, task) {
    if (!value) return "Результат появится после завершения.";
    const n = value.n ?? task.parameters.n;
    const factorial = value.factorial ?? value.current;
    return `${n}! = ${factorial}`;
  }

  function formatPrime(value) {
    if (!value) return "Проверка ещё не завершена.";
    const number = value.number;
    if (value.is_prime === true) return `Число ${number} — простое.`;
    if (value.is_prime === false) {
      if (number === 0 || number === 1) return `Число ${number} — не простое (особый случай).`;
      if (value.divisor === null || value.divisor === undefined) return `Число ${number} — не простое.`;
      return `Число ${number} — составное. Найден делитель: ${value.divisor}.`;
    }
    if (value.current_divisor === null || value.current_divisor === undefined) return `Проверка числа ${number} выполняется.`;
    return `Проверка числа ${number}: проверен делитель ${value.current_divisor}.`;
  }

  function formatProgress(value, task) {
    const completed = value?.completed_steps ?? (value?.completed ? value.steps : 0);
    const steps = task.parameters.steps;
    return `Выполнено шагов: ${completed} из ${steps}. Состояние: ${progressState(task.status)}.`;
  }

  function formatHumanResult(task, value, partial) {
    if (task.task_type === "square") return formatSquare(value);
    if (task.task_type === "factorial") return formatFactorial(value, task);
    if (task.task_type === "prime_check") return formatPrime(value);
    if (task.task_type === "progress_test") return formatProgress(value, task);
    if (task.task_type === "sierpinski") return "Результат отображается на Canvas.";
    return partial ? "Промежуточное состояние обновляется." : "Результат появится после завершения.";
  }

  function renderTechnical(task) {
    setText("parameters-json", pretty(task.parameters));
    setText("partial-json", pretty(task.partial_result));
    setText("result-json", pretty(task.result));
    setText("saved-state-json", pretty(task.checkpoint));
    setText("saved-state-time", task.checkpoint_updated_at ? `Последнее сохранение: ${dateText(task.checkpoint_updated_at)}` : "Сохранённого состояния пока нет.");
  }

  function renderSierpinskiSummary(task) {
    const summary = document.getElementById("sierpinski-summary");
    if (!summary || task.task_type !== "sierpinski") return;
    const frame = frames[selectedFrameIndex];
    const level = frame?.data?.level ?? task.partial_result?.level ?? 0;
    const depth = task.parameters.depth;
    const triangleCount = 3 ** level;
    setText("frame-level-label", "Уровень " + level + " из " + depth);
    const state = task.result ? "Построение завершено." : `Состояние: ${progressState(task.status)}.`;
    summary.textContent = `${state}\nТекущий уровень: ${level} из ${depth}.\nТреугольников на уровне: ${triangleCount.toLocaleString("ru-RU")}.\nСохранено кадров: ${frames.length}.`;
  }

  function renderResults(task) {
    if (task.task_type === "sierpinski") {
      renderSierpinskiSummary(task);
      return;
    }
    const resultCard = document.getElementById("result-card");
    const partialCard = document.getElementById("partial-result-card");
    if (!resultCard || !partialCard) return;
    const hasResult = task.result !== null && task.result !== undefined;
    const hasPartial = task.partial_result !== null && task.partial_result !== undefined;
    resultCard.hidden = false;
    setText("result", hasResult ? formatHumanResult(task, task.result, false) : "Результат появится после завершения.");
    partialCard.hidden = hasResult || !hasPartial;
    if (hasPartial) setText("partial-result", formatHumanResult(task, task.partial_result, true));
  }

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
    currentTask = task;
    const status = document.getElementById("task-status");
    status.textContent = statusLabels[task.status] || task.status;
    status.className = `status status-${task.status}`;
    setText("task-title", task.name || taskTypeLabels[task.task_type] || task.task_type);
    setText("task-type", taskTypeLabels[task.task_type] || task.task_type);
    renderTechnical(task);
    renderResults(task);
    const error = document.getElementById("task-error");
    error.textContent = task.error || "";
    error.hidden = !task.error;
    const progressValue = document.getElementById("progress-value");
    const progressBar = document.getElementById("progress-bar");
    const note = document.getElementById("progress-note");
    if (task.progress === null || task.progress === undefined) {
      progressValue.textContent = "Не передано";
      progressBar.classList.add("indeterminate");
      progressBar.style.width = "100%";
      note.textContent = task.status === "queued" ? "Задача ожидает свободного worker." : "Вычислитель пока не передал процент выполнения.";
    } else {
      progressValue.textContent = `${task.progress}%`;
      progressBar.classList.remove("indeterminate");
      progressBar.style.width = `${task.progress}%`;
      note.textContent = "Процент показывает ход алгоритма.";
    }
    document.getElementById("cancel-block").hidden = task.status !== "queued";
    const resumeBlock = document.getElementById("resume-block");
    const resumeFormBlock = document.getElementById("resume-form-block");
    const resumeNote = document.getElementById("resume-note");
    const canResume = Boolean(task.can_resume) && resumableStatuses.has(task.status);
    const resumeReason = task.resume_reason || "";
    resumeBlock.hidden = !canResume && !resumeReason;
    resumeFormBlock.hidden = !canResume;
    resumeNote.textContent = resumeReason;
    resumeNote.hidden = canResume || !resumeReason;
    document.getElementById("delete-block").hidden = !terminalStatuses.has(task.status);
    updateBudget(task);
    if (task.status === "queued") {
      window.AppLoading?.showPersistent("Ожидание worker…");
    } else if (task.status === "running") {
      window.AppLoading?.showPersistent("Выполняется вычисление…");
    } else {
      window.AppLoading?.hide();
    }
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
    const cssWidth = canvas.clientWidth || 640;
    const cssHeight = cssWidth * 520 / 640;
    const deviceScale = Math.min(window.devicePixelRatio || 1, 2);
    const pixelWidth = Math.max(1, Math.round(cssWidth * deviceScale));
    const pixelHeight = Math.max(1, Math.round(cssHeight * deviceScale));
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
    }
    const context = canvas.getContext("2d");
    context.setTransform(deviceScale, 0, 0, deviceScale, 0, 0);
    const level = Number(frame.data.level || 0);
    const padding = 22;
    const triangleHeight = Math.sqrt(3) / 2;
    const side = Math.min(cssWidth - padding * 2, (cssHeight - padding * 2) / triangleHeight);
    const height = side * triangleHeight;
    const originX = (cssWidth - side) / 2;
    const originY = (cssHeight - height) / 2;
    const minTriangleSide = 1.25;
    context.clearRect(0, 0, cssWidth, cssHeight);
    context.fillStyle = "#2457a6";
    function triangle(x, y, currentSide, remaining) {
      if (remaining === 0 || currentSide <= minTriangleSide) {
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
      setText("frame-selection", "Уровень не выбран.");
      renderSierpinskiSummary(currentTask);
      return;
    }
    selectedFrameIndex = Math.max(0, Math.min(index, frames.length - 1));
    const frame = frames[selectedFrameIndex];
    const slider = document.getElementById("frame-slider");
    if (slider) { slider.max = String(frames.length - 1); slider.value = String(selectedFrameIndex); }
    const previous = document.getElementById("previous-frame");
    const next = document.getElementById("next-frame");
    const latest = document.getElementById("latest-frame");
    if (previous) previous.disabled = selectedFrameIndex <= 0;
    if (next) next.disabled = selectedFrameIndex >= frames.length - 1;
    if (latest) latest.disabled = selectedFrameIndex >= frames.length - 1;
    drawSierpinski(frame);
    setText("frame-status", `Сохранено кадров: ${frames.length}.`);
    setText("frame-selection", `Уровень ${frame.data.level} · ${dateText(frame.saved_at)}${manualFrameSelection ? " · ручной просмотр" : " · последнее состояние"}`);
    renderSierpinskiSummary(currentTask);
  }

  async function refreshFrames() {
    if (!page.dataset.framesUrl) return;
    try {
      const response = await fetch(page.dataset.framesUrl, { credentials: "same-origin" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Не удалось получить историю построения.");
      frames = data.frames || [];
      if (!frames.length) { renderSelectedFrame(-1); return; }
      if (!manualFrameSelection || selectedFrameIndex < 0) renderSelectedFrame(frames.length - 1);
      else renderSelectedFrame(Math.min(selectedFrameIndex, frames.length - 1));
    } catch (error) {
      setText("frame-status", `Ошибка истории построения: ${error.message}`);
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
      window.AppLoading?.hide();
    }
    if (polling) timer = window.setTimeout(refresh, 2000);
  }

  function stopPolling() {
    polling = false;
    if (timer) window.clearTimeout(timer);
    document.getElementById("polling-note").textContent = "Обновление остановлено: задача завершила работу.";
  }

  async function copyTaskId() {
    const value = page.dataset.taskId;
    try {
      await navigator.clipboard.writeText(value);
    } catch (error) {
      const input = document.createElement("textarea");
      input.value = value;
      input.setAttribute("readonly", "");
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.appendChild(input);
      input.select();
      document.execCommand("copy");
      input.remove();
    }
    setText("copy-id-status", "ID скопирован");
    window.setTimeout(() => setText("copy-id-status", ""), 1800);
  }

  async function postAction(url, body, success) {
    const csrfInput = page.querySelector("[name=csrfmiddlewaretoken]");
    const box = document.getElementById("action-error");
    box.hidden = true;
    if (!csrfInput) { box.textContent = "Не удалось получить CSRF-токен."; box.hidden = false; return; }
    window.AppLoading?.show("Выполняется операция…");
    try {
      const response = await fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrfInput.value }, body: JSON.stringify(body || {}) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Операция не выполнена.");
      success(data);
    } catch (error) { window.AppLoading?.hide(); box.textContent = error.message; box.hidden = false; }
  }

  document.getElementById("copy-task-id")?.addEventListener("click", copyTaskId);
  document.getElementById("cancel-button")?.addEventListener("click", () => {
    if (window.confirm("Отменить ожидающую задачу?")) postAction(page.dataset.cancelUrl, {}, () => refresh(true));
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
  window.addEventListener("resize", () => {
    if (frames[selectedFrameIndex]) drawSierpinski(frames[selectedFrameIndex]);
  });
  updateTask(initial);
  renderMessages([]);
  refreshFrames();
  refresh(true);
})();
