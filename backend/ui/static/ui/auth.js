(function () {
  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    if (input.dataset.toggleReady) return;
    input.dataset.toggleReady = "true";
    const wrapper = document.createElement("div");
    wrapper.className = "password-control";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.appendChild(input);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "password-toggle";
    button.textContent = "Показать";
    button.setAttribute("aria-label", "Показать или скрыть пароль");
    button.addEventListener("click", function () {
      const visible = input.type === "text";
      input.type = visible ? "password" : "text";
      button.textContent = visible ? "Показать" : "Скрыть";
    });
    wrapper.appendChild(button);
  });
})();
