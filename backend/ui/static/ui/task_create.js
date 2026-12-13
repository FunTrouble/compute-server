(function () {
  const form = document.getElementById("task-create-form");
  if (!form) return;
  const typeField = document.getElementById("id_task_type");
  const squareFields = document.getElementById("square-fields");
  const progressFields = document.getElementById("progress-fields");
  const errorBox = document.getElementById("form-error");

  function showFields() {
    const progress = typeField.value === "progress_test";
    squareFields.hidden = progress;
    progressFields.hidden = !progress;
  }

  function numberOrNull(id) {
    const value = document.getElementById(id).value.trim();
    return value === "" ? null : Number(value);
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  typeField.addEventListener("change", showFields);
  showFields();
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    errorBox.hidden = true;
    const progress = typeField.value === "progress_test";
    const payload = {
      task_type: typeField.value,
      parameters: progress
        ? { steps: numberOrNull("id_steps"), step_duration_ms: numberOrNull("id_step_duration_ms"), fail_at: numberOrNull("id_fail_at") }
        : { value: numberOrNull("id_square_value") },
      time_limit_seconds: numberOrNull("id_time_limit_seconds"),
    };
    if (progress && payload.parameters.fail_at === null) payload.parameters.fail_at = null;
    const csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
    try {
      const response = await fetch(form.dataset.apiUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Не удалось поставить задачу в очередь.");
      window.location.href = `/tasks/${data.id}/`;
    } catch (error) {
      showError(error.message);
    }
  });
})();
