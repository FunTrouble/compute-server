(function () {
  const form = document.getElementById("task-create-form");
  if (!form) return;
  const typeField = document.getElementById("id_task_type");
  const moduleStep = document.getElementById("module-step");
  const parametersStep = document.getElementById("parameters-step");
  const errorBox = document.getElementById("form-error");
  const submitButton = document.getElementById("submit-task");
  const titles = { square: "Квадрат числа", progress_test: "Тест с прогрессом", factorial: "Факториал", prime_check: "Проверка простоты", sierpinski: "Треугольник Серпинского" };
  const fieldTypeByDomName = { square: "square", progress: "progress_test", factorial: "factorial", prime: "prime_check", sierpinski: "sierpinski" };

  function showFields() {
    const type = typeField.value;
    ["square", "progress", "factorial", "prime", "sierpinski"].forEach((name) => {
      const field = document.getElementById(`${name}-fields`);
      if (field) field.hidden = fieldTypeByDomName[name] !== type;
    });
    document.getElementById("frame-fields").hidden = type !== "sierpinski";
    document.getElementById("selected-module-title").textContent = `Параметры: ${titles[type] || type}`;
    document.querySelectorAll(".module-card").forEach((card) => {
      const selected = card.dataset.module === type;
      card.classList.toggle("selected", selected);
      card.setAttribute("aria-pressed", String(selected));
    });
  }

  function selectModule(type) {
    typeField.value = type;
    showFields();
    moduleStep.hidden = true;
    parametersStep.hidden = false;
    document.querySelector('[data-step-indicator="1"]').classList.remove("active");
    document.querySelector('[data-step-indicator="2"]').classList.add("active");
    document.getElementById("id_name")?.focus();
  }
  function backToModules() {
    parametersStep.hidden = true;
    moduleStep.hidden = false;
    document.querySelector('[data-step-indicator="1"]').classList.add("active");
    document.querySelector('[data-step-indicator="2"]').classList.remove("active");
  }
  function numberOrNull(id) {
    const element = document.getElementById(id);
    const value = element ? element.value.trim() : "";
    return value === "" ? null : Number(value);
  }
  function durationOrZero(id) { return numberOrNull(id) ?? 0; }
  function showError(message) { errorBox.textContent = message; errorBox.hidden = false; }
  function translateError(message, status, code) {
    if (code === "user_limit") return "Проявите немного терпения. Одновременно можно иметь не более пяти незавершённых задач. Дождитесь завершения одной из них или отмените задачу, ожидающую в очереди";
    if (code === "global_limit" || /global limit/i.test(message)) return "Очередь вычислений заполнена. Попробуйте повторить позже.";
    if (status === 429) return "Очередь временно недоступна из-за лимита. Попробуйте повторить позже.";
    const translations = [["Unknown task_type", "Выберите вычислительный модуль."], ["parameters.value", "Укажите целое число."], ["parameters.steps", "Количество шагов должно быть от 1 до 100."], ["parameters.n", "n должно быть от 0 до 1000."], ["parameters.number", "Число должно быть от 0 до 1 000 000 000 000."], ["parameters.depth", "Глубина должна быть от 0 до 10."], ["step_duration_ms", "Пауза шага должна быть от 0 до 10 000 мс."], ["time_limit_seconds", "Временной бюджет должен быть положительным целым числом."], ["frame_interval", "Интервал кадров должен быть положительным числом."], ["name must", "Название задачи должно быть не длиннее 200 символов."]];
    const match = translations.find(([needle]) => message.includes(needle));
    return match ? match[1] : "Не удалось поставить задачу в очередь. Проверьте поля и попробуйте ещё раз.";
  }
  function setBusy(busy) { submitButton.disabled = busy; submitButton.textContent = busy ? "Отправка…" : "Поставить в очередь"; }

  document.querySelectorAll(".module-card").forEach((card) => card.addEventListener("click", () => selectModule(card.dataset.module)));
  document.getElementById("back-to-modules")?.addEventListener("click", backToModules);
  document.getElementById("back-to-modules-bottom")?.addEventListener("click", backToModules);
  showFields();
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    errorBox.hidden = true;
    setBusy(true);
    const type = typeField.value;
    const parameters = type === "square" ? { value: numberOrNull("id_square_value") } :
      type === "progress_test" ? { steps: numberOrNull("id_steps"), step_duration_ms: durationOrZero("id_step_duration_ms"), fail_at: numberOrNull("id_fail_at") } :
      type === "factorial" ? { n: numberOrNull("id_factorial_n"), step_duration_ms: durationOrZero("id_factorial_step_duration_ms") } :
      type === "prime_check" ? { number: numberOrNull("id_prime_number"), step_duration_ms: durationOrZero("id_prime_step_duration_ms") } :
      { depth: numberOrNull("id_sierpinski_depth"), step_duration_ms: durationOrZero("id_sierpinski_step_duration_ms") };
    const payload = { name: document.getElementById("id_name").value.trim(), task_type: type, parameters, time_limit_seconds: numberOrNull("id_time_limit_seconds"), frame_interval: type === "sierpinski" ? numberOrNull("id_frame_interval") : null };
    const csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
    try {
      const response = await fetch(form.dataset.apiUrl, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-CSRFToken": csrf }, body: JSON.stringify(payload) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw Object.assign(new Error(data.error || "request failed"), { status: response.status, code: data.code });
      window.location.href = `/tasks/${data.id}/`;
    } catch (error) { showError(translateError(error.message, error.status, error.code)); setBusy(false); }
  });
})();
