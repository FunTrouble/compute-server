(function () {
  const indicator = document.querySelector("[data-loading-indicator]");
  if (!indicator) return;

  let delayedTimer = null;

  function clearDelayedTimer() {
    if (delayedTimer !== null) {
      window.clearTimeout(delayedTimer);
      delayedTimer = null;
    }
  }

  function setLabel(label) {
    const element = indicator.querySelector("[data-loading-label]");
    if (element && label) element.textContent = label;
  }

  function show(label, delay = 300) {
    clearDelayedTimer();
    setLabel(label);
    delayedTimer = window.setTimeout(() => {
      indicator.hidden = false;
      delayedTimer = null;
    }, delay);
  }

  function showPersistent(label) {
    clearDelayedTimer();
    setLabel(label);
    indicator.hidden = false;
  }

  function hide() {
    clearDelayedTimer();
    indicator.hidden = true;
  }

  window.AppLoading = { show, showPersistent, hide };

  document.querySelectorAll("form[data-loading-submit]").forEach((form) => {
    form.addEventListener("submit", () => {
      const label = form.dataset.loadingLabel || "Выполняется операция…";
      show(label);
    });
  });
  document.querySelectorAll("form[data-confirm-delete]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const message = form.dataset.confirmDelete || "Удалить задачу?";
      if (!window.confirm(message)) {
        event.preventDefault();
        return;
      }
      show(form.dataset.loadingLabel || "Удаление задачи…");
    });
  });
  document.querySelectorAll("a[data-loading-navigation]").forEach((link) => {
    link.addEventListener("click", () => {
      show(link.dataset.loadingLabel || "Загрузка…");
    });
  });
})();
