document.querySelectorAll("[data-password-toggle]").forEach((button) => {
  const input = document.getElementById(button.getAttribute("aria-controls"));
  if (!input) {
    return;
  }

  button.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    button.setAttribute("aria-pressed", String(show));
    button.setAttribute("aria-label", show ? "Parolayı gizle" : "Parolayı göster");
    button.setAttribute("title", show ? "Parolayı gizle" : "Parolayı göster");
  });
});
