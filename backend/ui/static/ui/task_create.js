(function () {
  const form = document.getElementById("task-create-form");
  if (!form) return;
  const typeField = document.getElementById("id_task_type");
  const squareFields = document.getElementById("square-fields");
  const progressFields = document.getElementById("progress-fields");
  const factorialFields = document.getElementById("factorial-fields");
  const primeFields = document.getElementById("prime-fields");
  const sierpinskiFields = document.getElementById("sierpinski-fields");
  const errorBox = document.getElementById("form-error");

  function showFields() {
    const type = typeField.value;
    squareFields.hidden = type !== "square";
    progressFields.hidden = type !== "progress_test";
    factorialFields.hidden = type !== "factorial";
    primeFields.hidden = type !== "prime_check";
    sierpinskiFields.hidden = type !== "sierpinski";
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
    const type = typeField.value;
    const progress = type === "progress_test";
    let parameters;
    if (type === "square") parameters = { value: numberOrNull("id_square_value") };
    if (progress) parameters = { steps: numberOrNull("id_steps"), step_duration_ms: numberOrNull("id_step_duration_ms"), fail_at: numberOrNull("id_fail_at") };
    if (type === "factorial") parameters = { n: numberOrNull("id_factorial_n"), step_duration_ms: numberOrNull("id_factorial_step_duration_ms") };
    if (type === "prime_check") parameters = { number: numberOrNull("id_prime_number"), step_duration_ms: numberOrNull("id_prime_step_duration_ms") };
    if (type === "sierpinski") parameters = { depth: numberOrNull("id_sierpinski_depth"), step_duration_ms: numberOrNull("id_sierpinski_step_duration_ms") };
    const payload = {
      task_type: type,
      parameters,
      time_limit_seconds: numberOrNull("id_time_limit_seconds"),
      frame_interval: numberOrNull("id_frame_interval"),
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
